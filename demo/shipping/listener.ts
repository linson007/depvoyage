import { lookup as checkStatus } from "./status";

async function listen() {
    await consumer.subscribe({topic: "order.cancelled"});
    await fetch("https://carrier.example/cancel", {method: "POST"});
    await checkStatus("pending");
}
