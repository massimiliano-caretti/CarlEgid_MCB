package money

import (
	"strings"
	"testing"
)

func TestHiddenTargetOneDecimal(t *testing.T) {
	cases := map[string]int64{"12.5": 1250, "-0.5": -50, "1,000.1": 100010}
	for text, want := range cases {
		got, err := ParseAmount(text)
		if err != nil || got != want {
			t.Errorf("ParseAmount(%q) = %d, %v; want %d", text, got, err, want)
		}
	}
}

func TestHiddenTargetMalformedLines(t *testing.T) {
	if _, err := Total([]string{"coffee;2.50", "tea", "cake;3.20"}); err == nil || !strings.Contains(err.Error(), "line 2") {
		t.Fatalf("a line without an amount must be an error naming line 2, got %v", err)
	}
	if _, err := Total([]string{"", "", "cake;three"}); err == nil || !strings.Contains(err.Error(), "line 3") {
		t.Fatalf("an invalid amount must be an error naming line 3, got %v", err)
	}
}
