package cmd

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"strconv"
	"strings"

	"github.com/charmbracelet/x/ansi"
	"github.com/spf13/cobra"

	"github.com/ktypez/vaultctl/cli/internal/client"
	"github.com/ktypez/vaultctl/cli/internal/deliver"
	"github.com/ktypez/vaultctl/cli/internal/spin"
	"github.com/ktypez/vaultctl/cli/internal/theme"
)

var force bool

// ------------------------------------------------------------------- copy

var copyCmd = &cobra.Command{
	Use:     "copy <name>",
	Aliases: []string{"cp"},
	Short:   "Copy a secret to the clipboard (OSC52)",
	Long: "Copy a secret to the system clipboard via OSC52 (works over SSH).\n\n" +
		theme.Dim.Render("The secret is redacted from terminal echoes but the clipboard\n") +
		theme.Dim.Render("retains it. Clear the clipboard when you are done."),
	Args: cobra.ExactArgs(1),
	RunE: func(cmd *cobra.Command, args []string) error {
		if err := ensureSession(); err != nil {
			return err
		}
		name := args[0]
		var value string
		if err := spin.Run("reading "+name, func() error {
			var e error
			value, e = Vault.Get(name)
			return e
		}); err != nil {
			return err
		}
		if !spin.IsTTY(os.Stdout) {
			return fmt.Errorf("copy needs a terminal (stdout is not a TTY)")
		}
		os.Stdout.WriteString(ansi.SetSystemClipboard(value))
		fmt.Println(theme.Ok.Render("✓ ") + "copied " + theme.Accent.Render(name) +
			theme.Dim.Render(" to clipboard"))
		return nil
	},
}

// ------------------------------------------------------------------- exec

var (
	execEnv      string
	execFD       string
	execCredFile string
)

var execCmd = &cobra.Command{
	Use:   "exec <name> [--env VAR | --fd VAR[=3] | --credfile VAR] -- <command> [args...]",
	Short: "Run a command with the secret injected (child output masked)",
	Long: "Inject a secret into a child process and stream its output with the\n" +
		"secret redacted. The value is never printed.\n\n" +
		theme.Dim.Render("--env VAR        place the value in VAR (default: the entry name)\n") +
		theme.Dim.Render("--fd VAR         pass the value on inherited fd 3; VAR holds only \"3\"\n") +
		theme.Dim.Render("--credfile VAR   write a 0400 file; VAR holds only its path\n\n") +
		theme.Dim.Render("The fd and credfile modes keep the value out of the environment\n") +
		theme.Dim.Render("entirely (docs/gateway.md §9)."),
	Args: cobra.MinimumNArgs(1),
	RunE: func(cmd *cobra.Command, args []string) error {
		dash := cmd.ArgsLenAtDash()
		if dash < 1 {
			return fmt.Errorf("usage: vaultctl exec <name> [--env VAR | --fd VAR | --credfile VAR] -- <command> [args...]")
		}
		modes := 0
		for _, s := range []string{execEnv, execFD, execCredFile} {
			if s != "" {
				modes++
			}
		}
		if modes > 1 {
			return fmt.Errorf("--env, --fd and --credfile are mutually exclusive")
		}
		name := args[0]
		child := args[dash:]
		if len(child) == 0 {
			return fmt.Errorf("missing command after --")
		}
		if err := ensureSession(); err != nil {
			return err
		}

		var value string
		if err := spin.Run("reading "+name, func() error {
			var e error
			value, e = Vault.Get(name)
			return e
		}); err != nil {
			return err
		}

		ctx, cancel := context.WithCancel(context.Background())
		defer cancel()
		c := exec.CommandContext(ctx, child[0], child[1:]...)
		c.Stdin = os.Stdin

		// cleanup runs explicitly below because os.Exit (used to propagate the
		// child's status) skips deferred calls, and a leftover credential file
		// must not survive the child.
		var cleanup func()
		switch {
		case execFD != "":
			varname, fdnum, err := parseFD(execFD)
			if err != nil {
				return err
			}
			d, err := deliver.NewFD(value)
			if err != nil {
				return err
			}
			cleanup = func() { d.Close() }
			c.ExtraFiles = []*os.File{d.File}
			c.Env = append(os.Environ(), fmt.Sprintf("%s=%d", varname, fdnum))
		case execCredFile != "":
			d, err := deliver.NewCredFile(value, "secret")
			if err != nil {
				return err
			}
			cleanup = func() { d.Close() }
			c.Env = append(os.Environ(), execCredFile+"="+d.Path)
		default:
			varname := execEnv
			if varname == "" {
				varname = name
			}
			c.Env = append(os.Environ(), varname+"="+value)
		}

		masker := client.NewMasker(value)
		// Always mask: "the value is never printed" is a documented
		// guarantee, and a piped redirect (`> log.txt`) must not leak it.
		outWriter := &maskWriter{w: os.Stdout, m: masker}
		errWriter := &maskWriter{w: os.Stderr, m: masker}
		c.Stdout, c.Stderr = outWriter, errWriter

		err := c.Run()
		outWriter.Flush()
		errWriter.Flush()
		if cleanup != nil {
			cleanup()
		}
		if err == nil {
			return nil
		}
		if ee, ok := err.(*exec.ExitError); ok {
			os.Exit(ee.ExitCode())
		}
		return err
	},
}

// parseFD parses "--fd VAR" or "--fd VAR=N" and returns the child env name and
// descriptor number. A single credential maps to ExtraFiles[0], i.e. child fd
// 3, so only 3 is accepted.
func parseFD(spec string) (string, int, error) {
	name, numStr := spec, "3"
	if i := strings.IndexByte(spec, '='); i >= 0 {
		name, numStr = spec[:i], spec[i+1:]
	}
	if name == "" {
		return "", 0, fmt.Errorf("--fd needs a variable name, e.g. --fd VAR or --fd VAR=3")
	}
	n, err := strconv.Atoi(numStr)
	if err != nil || n != 3 {
		return "", 0, fmt.Errorf("--fd supports only fd 3 for a single credential, got %q", numStr)
	}
	return name, n, nil
}

// maskWriter wraps an io.Writer and redacts the secret, line-buffered so
// fragments split across writes are still caught.
type maskWriter struct {
	w   *os.File
	m   *client.Masker
	buf strings.Builder
}

func (mw *maskWriter) Write(p []byte) (int, error) {
	mw.buf.Write(p)
	for {
		s := mw.buf.String()
		i := strings.IndexByte(s, '\n')
		if i < 0 {
			break
		}
		line := s[:i+1]
		mw.buf.Reset()
		mw.buf.WriteString(s[i+1:])
		if _, err := mw.w.Write(mw.m.Mask([]byte(line))); err != nil {
			return 0, err
		}
	}
	return len(p), nil
}

func (mw *maskWriter) Flush() {
	if mw.buf.Len() > 0 {
		mw.w.Write(mw.m.Mask([]byte(mw.buf.String())))
		mw.buf.Reset()
	}
}

// ------------------------------------------------------------------ audit

var auditCmd = &cobra.Command{
	Use:   "audit [n]",
	Short: "Show the last n audit records",
	Long: "Show audit records (JSONL on the server). Secret values are never\n" +
		"recorded.",
	Args: cobra.MaximumNArgs(1),
	RunE: func(cmd *cobra.Command, args []string) error {
		if err := ensureSession(); err != nil {
			return err
		}
		n := 100
		if len(args) == 1 {
			if _, err := fmt.Sscanf(args[0], "%d", &n); err != nil || n <= 0 {
				return fmt.Errorf("n must be a positive integer")
			}
		}
		var recs []client.AuditRecord
		if err := spin.Run("reading audit log", func() error {
			var e error
			recs, e = Vault.Audit(n)
			return e
		}); err != nil {
			return err
		}
		if !pretty() {
			// Legacy contract: one JSON record per line.
			enc := json.NewEncoder(os.Stdout)
			for _, r := range recs {
				if err := enc.Encode(r); err != nil {
					return err
				}
			}
			return nil
		}
		fmt.Println(theme.Title.Render("audit") +
			theme.Faint.Render(fmt.Sprintf("  last %d", len(recs))))
		fmt.Println(theme.RuleLine(theme.Width() - 2))
		if len(recs) == 0 {
			fmt.Println(theme.Dim.Render("no audit records"))
			return nil
		}
		for _, r := range recs {
			fmt.Println(auditLine(r))
		}
		return nil
	},
}

func auditLine(r client.AuditRecord) string {
	ts := r.TS
	if len(ts) >= 19 && strings.Contains(ts, "T") {
		ts = strings.Replace(ts[:19], "T", " ", 1)
	}
	mark := theme.Dim.Render("·")
	if r.Decision == "deny" || r.Decision == "denied" {
		mark = theme.Error.Render("✗")
	} else if r.Decision == "allow" || r.Decision == "allowed" {
		mark = theme.Ok.Render("✓")
	}
	parts := []string{theme.Faint.Render(ts), mark}
	if r.Action != "" {
		parts = append(parts, theme.Dim.Render(r.Action))
	}
	if r.Name != "" {
		parts = append(parts, theme.Entry.Render(r.Name))
	}
	if r.Reason != "" {
		parts = append(parts, theme.Faint.Render(r.Reason))
	}
	if r.Remote != "" {
		parts = append(parts, theme.Faint.Render(r.Remote))
	}
	return strings.Join(parts, "  ")
}
