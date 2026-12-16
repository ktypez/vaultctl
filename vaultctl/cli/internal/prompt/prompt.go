// Package prompt provides masked terminal prompts for secrets.
//
// Prompts are written to stderr and input is read with echo disabled
// (golang.org/x/term), so a secret value never reaches stdout — the data
// channel scripts and agents consume — and is never echoed back.
package prompt

import (
	"bufio"
	"errors"
	"fmt"
	"os"
	"strings"

	"golang.org/x/term"
)

// masked prompts for one secret value with echo disabled.
func masked(label string) (string, error) {
	fmt.Fprint(os.Stderr, label+": ")
	b, err := term.ReadPassword(int(os.Stdin.Fd()))
	fmt.Fprintln(os.Stderr)
	if err != nil {
		return "", err
	}
	return string(b), nil
}

// Password prompts for the master password (masked).
func Password(title string) (string, error) {
	pw, err := masked(title)
	if err != nil {
		return "", err
	}
	if pw == "" {
		return "", errors.New("password cannot be empty")
	}
	return pw, nil
}

// Secret prompts for a secret value (masked), used by `set` without a value.
func Secret(title string) (string, error) {
	v, err := masked(title)
	if err != nil {
		return "", err
	}
	if v == "" {
		return "", errors.New("value cannot be empty")
	}
	return v, nil
}

// NewPassword prompts twice for a new master password and confirms they match.
func NewPassword() (string, error) {
	fmt.Fprintln(os.Stderr, "There is no recovery. Losing it means losing the vault.")
	pw, err := masked("New master password")
	if err != nil {
		return "", err
	}
	if len(pw) < 8 {
		return "", errors.New("use at least 8 characters")
	}
	again, err := masked("Confirm new master password")
	if err != nil {
		return "", err
	}
	if again != pw {
		return "", errors.New("passwords do not match")
	}
	return pw, nil
}

// Confirm asks a yes/no question, defaulting to no.
func Confirm(title, description string) (bool, error) {
	if description != "" {
		fmt.Fprintln(os.Stderr, description)
	}
	fmt.Fprintf(os.Stderr, "%s [y/N] ", title)
	line, err := bufio.NewReader(os.Stdin).ReadString('\n')
	if err != nil && line == "" {
		return false, err
	}
	answer := strings.TrimSpace(line)
	return strings.EqualFold(answer, "y") || strings.EqualFold(answer, "yes"), nil
}
