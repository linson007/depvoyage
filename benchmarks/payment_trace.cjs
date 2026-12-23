// Opt-in runtime benchmark only. Executes the pinned payment function with local flags.
const assert = require("node:assert/strict");
const { context, propagation, trace, SpanStatusCode } = require("@opentelemetry/api");
const { AsyncLocalStorageContextManager } = require("@opentelemetry/context-async-hooks");
const { TracerProvider, SimpleSpanProcessor, InMemorySpanExporter } = require("@opentelemetry/sdk-trace");
const { resourceFromAttributes } = require("@opentelemetry/resources");
const { JsonTraceSerializer } = require("@opentelemetry/otlp-transformer");
const { InMemoryProvider, OpenFeature } = require("@openfeature/server-sdk");

const exporter = new InMemorySpanExporter();
function provider(name) {
  return new TracerProvider({
    resource: resourceFromAttributes({"service.name": name, "deployment.environment.name": "test"}),
    spanProcessors: [new SimpleSpanProcessor({ exporter })],
  });
}
const grpc = require("@grpc/grpc-js");
const loader = require("@grpc/proto-loader");
const { W3CTraceContextPropagator } = require("@opentelemetry/core");
const { PaymentService } = grpc.loadPackageDefinition(loader.loadSync("demo.proto")).oteldemo;
const propagator = new W3CTraceContextPropagator();
context.setGlobalContextManager(new AsyncLocalStorageContextManager().enable());
const fail = process.argv[2] === "fail";

function substitute(name, exports) {
  const id = require.resolve(name);
  require.cache[id] = {id, filename: id, loaded: true, exports};
}

async function payment() {
  const sdk = provider("payment");
  trace.setGlobalTracerProvider(sdk);
  const flags = new InMemoryProvider({
    paymentFailure: {variants: {on: 1, off: 0}, defaultVariant: fail ? "on" : "off", disabled: false},
    emitRawPii: {variants: {off: false}, defaultVariant: "off", disabled: false},
  });
  substitute("@openfeature/flagd-provider", {FlagdProvider: class { constructor() { return flags; } }});
  substitute("./logger", {info() {}});
  const { charge } = require("./charge");
  const server = new grpc.Server();
  await new Promise((resolve, reject) => {
    server.addService(PaymentService.service, {
      async charge(call, callback) {
        const remote = propagator.extract(context.active(), call.metadata.getMap(), {get: (c, key) => c[key], keys: Object.keys});
        const baggage = propagation.createBaggage({synthetic_request: {value: "true"}});
        try {
          const result = await context.with(propagation.setBaggage(remote, baggage), () => charge(call.request));
          callback(null, result);
        } catch (error) {
          callback(error);
        } finally {
          server.tryShutdown(resolve);
        }
      }
    });
    server.bindAsync(process.env.KIND_PAYMENT ? "0.0.0.0:50051" : "127.0.0.1:0", grpc.ServerCredentials.createInsecure(), (error, port) => {
      if (error) reject(error);
      else process.stdout.write(String(port) + "\n");
    });
  });
  await sdk.forceFlush();
  const spans = exporter.getFinishedSpans();
  assert.equal(spans.length, 1);
  const child = spans[0];
  assert.equal(child.attributes["user_agent.synthetic.type"], "test");
  if (!fail) assert.equal(child.attributes["demo.payment.charged"], false);
  assert.equal(child.status.code === SpanStatusCode.ERROR, fail);
  await OpenFeature.close();
}

async function checkout(port) {
  const sdk = provider("checkout");
  const client = new PaymentService(process.env.KIND_PAYMENT ? "payment:50051" : "127.0.0.1:" + port, grpc.credentials.createInsecure());
  await sdk.getTracer("fixture").startActiveSpan("checkout", async span => {
    const metadata = new grpc.Metadata();
    propagator.inject(context.active(), metadata, {set: (carrier, k, v) => carrier.set(k, v)});
    const request = {
      amount: {currencyCode: "USD", units: 1, nanos: 0},
      creditCard: {creditCardNumber: "4111111111111111", creditCardExpirationYear: 2099, creditCardExpirationMonth: 1},
    };
    try {
      if (process.env.KIND_PAYMENT) {
        await new Promise((resolve, reject) => {
          client.waitForReady(Date.now() + 30000, err => err ? reject(err) : resolve());
        });
      }
      await new Promise((resolve, reject) => {
        client.charge(request, metadata, {deadline: Date.now() + 5000},
          (err, result) => err ? reject(err) : resolve(result));
      });
      assert(!fail);
    } catch (err) {
      if (!fail || !err.message.includes("Payment request failed")) throw err;
      span.setStatus({code: SpanStatusCode.ERROR});
    } finally {
      client.close();
      span.end();
    }
  });
  await sdk.forceFlush();
}

const run = process.argv[3] ? checkout(process.argv[3]) : payment();
run.then(() => process.stdout.write(JsonTraceSerializer.serializeRequest(exporter.getFinishedSpans())))
   .catch(err => {console.error(err); process.exitCode = 1;});
