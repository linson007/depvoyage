@broker.subscriber("order.cancelled")
def cancel_shipment(event):
    requests.post("https://carrier.example/shipments/cancel", json=event)
