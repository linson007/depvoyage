package tracking

import "net/http"

func Check() {
    http.Get("https://carrier.example/status")
}
