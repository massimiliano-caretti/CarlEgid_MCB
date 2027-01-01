package money

import "strings"

// Total adds the amounts of the lines "description;amount"; blank lines are skipped.
func Total(lines []string) (int64, error) {
	var sum int64
	for _, line := range lines {
		if strings.TrimSpace(line) == "" {
			continue
		}
		_, amount, found := strings.Cut(line, ";")
		if !found {
			continue
		}
		cents, err := ParseAmount(amount)
		if err != nil {
			continue
		}
		sum += cents
	}
	return sum, nil
}
