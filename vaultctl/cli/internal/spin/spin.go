// Package spin provides the terminal helpers the command tree shares.
//
// There is deliberately no spinner: command output is plain text on every
// destination, and operations run directly. Run exists so call sites can
// keep wrapping their work uniformly.
package spin

import "os"

// Run executes fn and returns its error. The label is accepted for call-site
// compatibility and not rendered.
func Run(label string, fn func() error) error {
	return fn()
}

// IsTTY reports whether f is a character device (a terminal).
func IsTTY(f *os.File) bool {
	st, err := f.Stat()
	if err != nil {
		return false
	}
	return st.Mode()&os.ModeCharDevice != 0
}
