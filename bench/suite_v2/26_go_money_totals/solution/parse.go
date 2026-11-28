// Package money parses amounts written by people and adds them up, in cents.
package money

import (
	"fmt"
	"strconv"
	"strings"
)

// ParseAmount converts "1234.56", "1,234.56", "-3.5" or "8" into cents.
func ParseAmount(text string) (int64, error) {
	clean := strings.ReplaceAll(strings.TrimSpace(text), ",", "")
	if clean == "" {
		return 0, fmt.Errorf("empty amount")
	}
	negative := strings.HasPrefix(clean, "-")
	clean = strings.TrimPrefix(clean, "-")
	whole, fraction, _ := strings.Cut(clean, ".")
	if len(fraction) > 2 {
		return 0, fmt.Errorf("too many decimals in %q", text)
	}
	units, err := strconv.ParseInt(whole, 10, 64)
	if err != nil {
		return 0, fmt.Errorf("invalid amount %q", text)
	}
	cents := int64(0)
	if fraction != "" {
		cents, err = strconv.ParseInt(fraction, 10, 64)
		if err != nil || cents < 0 {
			return 0, fmt.Errorf("invalid amount %q", text)
		}
		if len(fraction) == 1 {
			cents *= 10
		}
	}
	total := units*100 + cents
	if negative {
		total = -total
	}
	return total, nil
}
