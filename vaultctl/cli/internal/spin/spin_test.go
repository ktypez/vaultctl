package spin

import (
	"errors"
	"os"
	"testing"
)

func TestRunPassesThrough(t *testing.T) {
	ran := false
	if err := Run("op", func() error { ran = true; return nil }); err != nil {
		t.Fatalf("Run returned %v, want nil", err)
	}
	if !ran {
		t.Fatal("Run did not execute fn")
	}

	want := errors.New("boom")
	if err := Run("op", func() error { return want }); !errors.Is(err, want) {
		t.Fatalf("Run returned %v, want %v", err, want)
	}
}

func TestIsTTYNonTerminal(t *testing.T) {
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer r.Close()
	defer w.Close()
	if IsTTY(w) {
		t.Fatal("pipe write end reported as TTY")
	}
}
