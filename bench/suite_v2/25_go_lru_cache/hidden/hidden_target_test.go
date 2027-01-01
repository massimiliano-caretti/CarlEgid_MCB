package lrucache

import (
	"reflect"
	"testing"
)

func TestHiddenTargetEvictsLeastRecentlyUsed(t *testing.T) {
	cache := New(2)
	cache.Put("a", 1)
	cache.Put("b", 2)
	cache.Put("c", 3)
	if _, ok := cache.Get("a"); ok {
		t.Fatal("a should have been evicted (least recently used)")
	}
	if value, ok := cache.Get("b"); !ok || value != 2 {
		t.Fatalf("b should still be cached, got %d, %v", value, ok)
	}
}

func TestHiddenTargetGetRefreshesRecency(t *testing.T) {
	cache := New(2)
	cache.Put("a", 1)
	cache.Put("b", 2)
	cache.Get("a")
	cache.Put("c", 3)
	if want := []string{"c", "a"}; !reflect.DeepEqual(cache.Keys(), want) {
		t.Fatalf("Keys() = %v; want %v", cache.Keys(), want)
	}
	if _, ok := cache.Get("b"); ok {
		t.Fatal("b should have been evicted: a was used more recently")
	}
}
