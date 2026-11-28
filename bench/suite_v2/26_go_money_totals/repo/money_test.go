package money

import "testing"

func TestParseWholeAndCents(t *testing.T) {
	cases := map[string]int64{"12.34": 1234, "1,234.00": 123400, "-3.07": -307, "8": 800}
	for text, want := range cases {
		got, err := ParseAmount(text)
		if err != nil || got != want {
			t.Errorf("ParseAmount(%q) = %d, %v; want %d", text, got, err, want)
		}
	}
}

func TestTotalOfValidLines(t *testing.T) {
	got, err := Total([]string{"coffee;2.50", "", "cake;3.20"})
	if err != nil || got != 570 {
		t.Fatalf("Total = %d, %v; want 570", got, err)
	}
}
