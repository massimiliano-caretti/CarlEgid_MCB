#include <stdio.h>

#include "ringbuf.h"

static int failures = 0;
#define CHECK(cond) do { if (!(cond)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #cond); failures++; } } while (0)

int main(void) {
    CHECK(ringbuf_new(0) == NULL);
    ringbuf *rb = ringbuf_new(2);
    int v = 42;
    CHECK(ringbuf_capacity(rb) == 2);
    CHECK(ringbuf_pop(rb, &v) == false && v == 42);
    CHECK(ringbuf_push(rb, 7) && ringbuf_size(rb) == 1);
    CHECK(ringbuf_push(rb, 8) && ringbuf_push(rb, 9) == false);
    CHECK(ringbuf_pop(rb, &v) && v == 7);
    ringbuf_free(rb);
    printf("%s\n", failures ? "FAILED" : "OK");
    return failures ? 1 : 0;
}
