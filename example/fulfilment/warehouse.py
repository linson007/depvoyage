@broker.subscriber("order.cancelled")
def release_inventory(event):
    requests.post("https://wms.example/reservations/release", json=event)
