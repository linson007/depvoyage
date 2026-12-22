@app.post("/orders/{order_id}/cancel")
async def cancel_order(order_id):
    await broker.publish({"order_id": order_id}, topic="order.cancelled")
