@RequestMapping("/v1")
class OrderController {
    @PostMapping("/orders/cancel")
    void cancel(Order order) {
        kafkaTemplate.send("${orders.topic}", order);
    }
}
