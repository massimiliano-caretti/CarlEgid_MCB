#include "ringbuf.h"

#include <stdlib.h>

struct ringbuf {
    size_t capacity;
    size_t head;   /* next slot to write */
    size_t tail;   /* next slot to read */
    size_t count;
    int data[];
};

ringbuf *ringbuf_new(size_t capacity) {
    if (capacity == 0) return NULL;
    ringbuf *rb = malloc(sizeof(ringbuf) + capacity * sizeof(int));
    if (!rb) return NULL;
    rb->capacity = capacity;
    rb->head = rb->tail = rb->count = 0;
    return rb;
}

void ringbuf_free(ringbuf *rb) { free(rb); }

bool ringbuf_push(ringbuf *rb, int value) {
    if (rb->count == rb->capacity) return false;
    rb->data[rb->head] = value;
    rb->head = (rb->head + 1) % rb->capacity;
    rb->count++;
    return true;
}

bool ringbuf_pop(ringbuf *rb, int *value) {
    if (rb->count == 0) return false;
    *value = rb->data[rb->tail];
    rb->tail++;
    if (rb->tail > rb->capacity) rb->tail = 0;
    rb->count--;
    return true;
}

size_t ringbuf_size(const ringbuf *rb) { return rb->count; }

size_t ringbuf_capacity(const ringbuf *rb) { return rb->capacity; }
