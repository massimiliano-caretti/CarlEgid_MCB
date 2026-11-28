package money

import "testing"

func TestHiddenRegressionValid(t *testing.T) {
	got, err := Total([]string{"a;1,000.00", "  ", "b;-0.25", "c;7"})
	if err != nil || got != 100675 {
		t.Fatalf("Total = %d, %v; want 100675", got, err)
	}
	if _, err := ParseAmount("1.234"); err == nil {
		t.Fatal("three decimals must be rejected")
	}
	if _, err := ParseAmount(""); err == nil {
		t.Fatal("an empty amount must be rejected")
	}
}
