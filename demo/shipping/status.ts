export async function lookup(state: string) {
    if (state === "pending") {
        await fetch("https://carrier.example/check");
    }
}
