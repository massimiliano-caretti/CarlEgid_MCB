#ifndef RINGBUF_H
#define RINGBUF_H

#include <stdbool.h>
#include <stddef.h>

typedef struct ringbuf ringbuf;

/* A FIFO of ints with a fixed capacity. */
ringbuf *ringbuf_new(size_t capacity);
void ringbuf_free(ringbuf *rb);
bool ringbuf_push(ringbuf *rb, int value);   /* false when full */
bool ringbuf_pop(ringbuf *rb, int *value);   /* false when empty */
size_t ringbuf_size(const ringbuf *rb);
size_t ringbuf_capacity(const ringbuf *rb);

#endif
