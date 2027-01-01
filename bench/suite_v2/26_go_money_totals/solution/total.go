package money

import (
	"fmt"
	"strings"
)

// Total adds the amounts of the lines "description;amount"; blank lines are skipped.
func Total(lines []string) (int64, error) {
	var sum int64
	for index, line := range lines {
		if strings.TrimSpace(line) == "" {
			continue
		}
		_, amount, found := strings.Cut(line, ";")
		if !found {
			return 0, fmt.Errorf("line %d: missing amount", index+1)
		}
		cents, err := ParseAmount(amount)
		if err != nil {
			return 0, fmt.Errorf("line %d: %w", index+1, err)
		}
		sum += cents
	}
	return sum, nil
}
