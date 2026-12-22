@broker.subscriber("order.cancelled")
def release(event):
    quantity = event.quantity
    if event.confirmed:
        release_stock(quantity)


def release_stock(quantity):
    requests.post("https://wms.example/release", json=quantity)
