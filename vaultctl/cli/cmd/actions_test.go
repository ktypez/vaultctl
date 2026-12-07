package cmd

import "testing"

func TestParseFD(t *testing.T) {
	cases := []struct {
		in      string
		name    string
		num     int
		wantErr bool
	}{
		{"TOKEN", "TOKEN", 3, false},
		{"TOKEN=3", "TOKEN", 3, false},
		{"=3", "", 0, true},
		{"TOKEN=1", "", 0, true},
		{"TOKEN=x", "", 0, true},
		{"", "", 0, true},
	}
	for _, tc := range cases {
		name, num, err := parseFD(tc.in)
		if tc.wantErr {
			if err == nil {
				t.Errorf("parseFD(%q): want error", tc.in)
			}
			continue
		}
		if err != nil {
			t.Errorf("parseFD(%q): %v", tc.in, err)
			continue
		}
		if name != tc.name || num != tc.num {
			t.Errorf("parseFD(%q) = (%q, %d), want (%q, %d)",
				tc.in, name, num, tc.name, tc.num)
		}
	}
}
