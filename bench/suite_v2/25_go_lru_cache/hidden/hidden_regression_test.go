package lrucache

import "testing"

func TestHiddenRegressionBasics(t *testing.T) {
	cache := New(0)
	cache.Put("x", 1)
	cache.Put("y", 2)
	if cache.Len() != 1 {
		t.Fatalf("a capacity below 1 must behave as 1, len %d", cache.Len())
	}
	if value, ok := cache.Get("y"); !ok || value != 2 {
		t.Fatalf("Get(y) = %d, %v", value, ok)
	}
	cache.Put("y", 7)
	if value, _ := cache.Get("y"); value != 7 {
		t.Fatalf("update lost: %d", value)
	}
}
