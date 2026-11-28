#include <stdio.h>

#include "ringbuf.h"

static int failures = 0;
#define CHECK(cond) do { if (!(cond)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #cond); failures++; } } while (0)

int main(void) {
    ringbuf *rb = ringbuf_new(4);
    int v = 0;
    CHECK(ringbuf_push(rb, 1) && ringbuf_push(rb, 2) && ringbuf_push(rb, 3));
    CHECK(ringbuf_pop(rb, &v) && v == 1);
    CHECK(ringbuf_pop(rb, &v) && v == 2);
    CHECK(ringbuf_push(rb, 4) && ringbuf_push(rb, 5) && ringbuf_push(rb, 6));
    CHECK(ringbuf_push(rb, 7) == false);
    int expected[] = {3, 4, 5, 6};
    for (int i = 0; i < 4; i++) {
        CHECK(ringbuf_pop(rb, &v) && v == expected[i]);
    }
    CHECK(ringbuf_size(rb) == 0);
    /* many laps around the buffer */
    int next_in = 100, next_out = 100;
    for (int round = 0; round < 1000; round++) {
        for (int k = 0; k < (round % 4) + 1; k++) {
            if (ringbuf_push(rb, next_in)) next_in++;
        }
        for (int k = 0; k < (round % 3) + 1; k++) {
            if (ringbuf_pop(rb, &v)) {
                CHECK(v == next_out);
                next_out++;
            }
        }
    }
    ringbuf_free(rb);
    rb = ringbuf_new(1);
    for (int i = 0; i < 5; i++) {
        CHECK(ringbuf_push(rb, i) && ringbuf_pop(rb, &v) && v == i);
    }
    ringbuf_free(rb);
    printf("%s\n", failures ? "FAILED" : "OK");
    return failures ? 1 : 0;
}
