package lrucache

import "testing"

func TestPutAndGet(t *testing.T) {
	cache := New(2)
	cache.Put("a", 1)
	cache.Put("b", 2)
	if value, ok := cache.Get("a"); !ok || value != 1 {
		t.Fatalf("Get(a) = %d, %v; want 1, true", value, ok)
	}
	if _, ok := cache.Get("missing"); ok {
		t.Fatal("Get(missing) reported a hit")
	}
	if cache.Len() != 2 {
		t.Fatalf("Len() = %d; want 2", cache.Len())
	}
}

func TestUpdateKeepsSize(t *testing.T) {
	cache := New(2)
	cache.Put("a", 1)
	cache.Put("a", 5)
	if value, _ := cache.Get("a"); value != 5 || cache.Len() != 1 {
		t.Fatalf("after update: value %d, len %d", value, cache.Len())
	}
}
