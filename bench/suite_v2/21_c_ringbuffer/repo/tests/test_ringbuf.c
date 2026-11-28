#include <stdio.h>

#include "ringbuf.h"

static int failures = 0;
#define CHECK(cond) do { if (!(cond)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #cond); failures++; } } while (0)

int main(void) {
    ringbuf *rb = ringbuf_new(3);
    int v = 0;
    CHECK(ringbuf_pop(rb, &v) == false);
    CHECK(ringbuf_push(rb, 1) && ringbuf_push(rb, 2) && ringbuf_push(rb, 3));
    CHECK(ringbuf_push(rb, 4) == false);
    CHECK(ringbuf_size(rb) == 3);
    CHECK(ringbuf_pop(rb, &v) && v == 1);
    CHECK(ringbuf_pop(rb, &v) && v == 2);
    ringbuf_free(rb);
    CHECK(ringbuf_new(0) == NULL);
    printf("%s\n", failures ? "FAILED" : "OK");
    return failures ? 1 : 0;
}
