// Package lrucache is a small fixed-capacity cache that evicts the least recently used entry.
package lrucache

import "container/list"

type entry struct {
	key   string
	value int
}

// Cache keeps at most capacity entries.
type Cache struct {
	capacity int
	order    *list.List // front = most recently used
	items    map[string]*list.Element
}

// New returns an empty cache; a capacity below 1 is treated as 1.
func New(capacity int) *Cache {
	if capacity < 1 {
		capacity = 1
	}
	return &Cache{capacity: capacity, order: list.New(), items: make(map[string]*list.Element)}
}

// Get returns the value of key and whether it was present; a hit makes the key the most recently used.
func (c *Cache) Get(key string) (int, bool) {
	element, ok := c.items[key]
	if !ok {
		return 0, false
	}
	c.order.MoveToFront(element)
	return element.Value.(*entry).value, true
}

// Put stores the value; when the cache is full the least recently used entry is evicted.
func (c *Cache) Put(key string, value int) {
	if element, ok := c.items[key]; ok {
		element.Value.(*entry).value = value
		c.order.MoveToFront(element)
		return
	}
	if c.order.Len() >= c.capacity {
		oldest := c.order.Back()
		c.order.Remove(oldest)
		delete(c.items, oldest.Value.(*entry).key)
	}
	c.items[key] = c.order.PushFront(&entry{key: key, value: value})
}

// Len is the number of entries.
func (c *Cache) Len() int {
	return c.order.Len()
}

// Keys lists the keys from the most to the least recently used.
func (c *Cache) Keys() []string {
	keys := make([]string, 0, c.order.Len())
	for element := c.order.Front(); element != nil; element = element.Next() {
		keys = append(keys, element.Value.(*entry).key)
	}
	return keys
}
