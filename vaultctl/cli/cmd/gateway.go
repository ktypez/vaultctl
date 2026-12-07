package cmd

import (
	"fmt"
	"time"

	"github.com/spf13/cobra"

	"github.com/ktypez/vaultctl/cli/internal/gw"
	"github.com/ktypez/vaultctl/cli/internal/spin"
	"github.com/ktypez/vaultctl/cli/internal/theme"
)

// Gateway connection flags (shared by every gw command).
var (
	gwURL        string
	identity     string
	identityFile string
)

// gwClient builds a gateway admin client from the flags + environment.
func gwClient() *gw.Client {
	c := gw.New(identity, identityFile)
	if gwURL != "" {
		c.Base = trimSlash(gwURL)
	}
	return c
}

func trimSlash(s string) string {
	for len(s) > 0 && s[len(s)-1] == '/' {
		s = s[:len(s)-1]
	}
	return s
}

func shortToken(tok string) string {
	if tok == "" {
		return ""
	}
	prefix := gw.TokenPrefix
	if len(tok) > len(prefix)+8 {
		return tok[:len(prefix)+8] + "…"
	}
	return tok
}

// ----------------------------------------------------------------- token

var tokenCmd = &cobra.Command{
	Use:   "token <entry>",
	Short: "Mint a capability placeholder from the gateway (agent side)",
	Long: "Ask the gateway for a placeholder bound to (you, entry). The value\n" +
		"stays in the gateway; you get a " + theme.Accent.Render("vlt_…") + " to send through the\n" +
		"proxy. This is the agent path (docs/gateway.md §4.4) and never returns\n" +
		"a secret.\n\n" +
		theme.Dim.Render("Requires an identity token: --identity-file, $VAULT_IDENTITY_FILE\n") +
		theme.Dim.Render("or $VAULT_IDENTITY."),
	Args: cobra.ExactArgs(1),
	RunE: func(cmd *cobra.Command, args []string) error {
		c := gwClient()
		var m gw.Mint
		if err := spin.Run("minting placeholder", func() error {
			var e error
			m, e = c.Mint(args[0])
			return e
		}); err != nil {
			return err
		}
		if !pretty() {
			// Pipe-friendly: the placeholder alone on one line.
			fmt.Println(m.Placeholder)
			return nil
		}
		fmt.Println(theme.Ok.Render("✓ ") + "placeholder for " +
			theme.Accent.Render(m.Entry))
		fmt.Println("  " + theme.Entry.Render(m.Placeholder))
		fmt.Println("  " + theme.Dim.Render("host ") + theme.Entry.Render(orDash(m.Host)) +
			"  " + theme.Dim.Render("expires ") + theme.Entry.Render(
			fmt.Sprintf("%s", time.Unix(m.ExpiresAt, 0).Format("15:04:05"))))
		if m.NeedsApproval {
			fmt.Println("  " + theme.Dim.Render("needs approval at use time (a human must allow it)"))
		}
		return nil
	},
}

func orDash(s string) string {
	if s == "" {
		return "-"
	}
	return s
}

// ---------------------------------------------------------------- whoami

var whoamiCmd = &cobra.Command{
	Use:   "whoami",
	Short: "Show the gateway principal for the current identity",
	Args:  cobra.NoArgs,
	RunE: func(cmd *cobra.Command, args []string) error {
		c := gwClient()
		var w gw.Whoami
		if err := spin.Run("asking gateway", func() error {
			var e error
			w, e = c.Whoami()
			return e
		}); err != nil {
			return err
		}
		if !pretty() {
			return writeJSON(map[string]any{
				"principal": w.Principal, "kind": w.Kind, "tier": w.Tier})
		}
		fmt.Println(theme.Panel.Render(
			kv("principal", w.Principal) + "\n" +
				kv("kind", w.Kind) + "\n" +
				kv("tier", w.Tier)))
		return nil
	},
}

// -------------------------------------------------------------- gw-status

var gwStatusCmd = &cobra.Command{
	Use:   "gw-status",
	Short: "Gateway health and pending approvals",
	Args:  cobra.NoArgs,
	RunE: func(cmd *cobra.Command, args []string) error {
		c := gwClient()
		var h gw.Health
		if err := spin.Run("checking gateway", func() error {
			var e error
			h, e = c.Health()
			return e
		}); err != nil {
			return err
		}
		principal, tier := "", ""
		var pending []gw.Pending
		pendingErr := ""
		if c.Token != "" {
			if w, err := c.Whoami(); err == nil {
				principal, tier = w.Principal, w.Tier
			}
			if p, err := c.Pending(); err == nil {
				pending = p
			} else {
				pendingErr = err.Error()
			}
		}
		if !pretty() {
			out := map[string]any{
				"gateway":        c.Base,
				"ok":             h.OK,
				"store_unlocked": h.StoreUnlocked,
				"pending":        len(pending),
			}
			if principal != "" {
				out["principal"] = principal
				out["tier"] = tier
			}
			return writeJSON(out)
		}
		fmt.Println(theme.Title.Render("gateway") +
			theme.Faint.Render("  "+c.Base))
		fmt.Println(theme.RuleLine(theme.Width() - 2))
		fmt.Println(kv("health", boolMark(h.OK)))
		fmt.Println(kv("store", storeMark(h.StoreUnlocked)))
		if c.Token == "" {
			fmt.Println(kv("identity", theme.Dim.Render("none (set VAULT_IDENTITY)")))
		} else {
			id := shortToken(c.Token)
			if principal != "" {
				id = principal + " · " + tier
			}
			fmt.Println(kv("identity", id))
		}
		if pendingErr != "" {
			fmt.Println(kv("pending", theme.Dim.Render(pendingErr)))
		} else {
			fmt.Println(kv("pending", fmt.Sprintf("%d", len(pending))))
		}
		return nil
	},
}

func storeMark(unlocked bool) string {
	if unlocked {
		return theme.Ok.Render("unlocked")
	}
	return theme.Dim.Render("locked / unreachable")
}

// --------------------------------------------------------------- pending

var pendingCmd = &cobra.Command{
	Use:   "pending",
	Short: "List held requests awaiting approval",
	Args:  cobra.NoArgs,
	RunE: func(cmd *cobra.Command, args []string) error {
		c := gwClient()
		var rows []gw.Pending
		if err := spin.Run("reading approvals", func() error {
			var e error
			rows, e = c.Pending()
			return e
		}); err != nil {
			return err
		}
		if !pretty() {
			return writeJSON(map[string]any{"pending": rows})
		}
		fmt.Println(theme.Title.Render("pending approvals") +
			theme.Faint.Render(fmt.Sprintf("  %d", len(rows))))
		fmt.Println(theme.RuleLine(theme.Width() - 2))
		if len(rows) == 0 {
			fmt.Println(theme.Dim.Render("nothing waiting"))
			return nil
		}
		for _, r := range rows {
			fmt.Printf("  %s  %s %s%s  %s\n",
				theme.Faint.Render(r.ID),
				theme.Dim.Render(r.Method),
				theme.Entry.Render(orDash(r.Host)),
				theme.Dim.Render(r.Path),
				theme.Accent.Render(r.EntryName))
		}
		return nil
	},
}

// ------------------------------------------------------- approve / deny

var approveCmd = &cobra.Command{
	Use:   "approve <id>",
	Short: "Approve a held request (trusted identity only)",
	Args:  cobra.ExactArgs(1),
	RunE: func(cmd *cobra.Command, args []string) error {
		c := gwClient()
		if err := spin.Run("approving", func() error {
			return c.Approve(args[0])
		}); err != nil {
			return err
		}
		if !pretty() {
			return writeJSON(map[string]any{"id": args[0], "decision": "allow"})
		}
		fmt.Println(theme.Ok.Render("✓ ") + "approved " + theme.Accent.Render(args[0]))
		return nil
	},
}

var denyCmd = &cobra.Command{
	Use:   "deny <id>",
	Short: "Deny a held request (trusted identity only)",
	Args:  cobra.ExactArgs(1),
	RunE: func(cmd *cobra.Command, args []string) error {
		c := gwClient()
		if err := spin.Run("denying", func() error {
			return c.Deny(args[0])
		}); err != nil {
			return err
		}
		if !pretty() {
			return writeJSON(map[string]any{"id": args[0], "decision": "deny"})
		}
		fmt.Println(theme.Ok.Render("✓ ") + "denied " + theme.Accent.Render(args[0]))
		return nil
	},
}

// ---------------------------------------------------- principals / revoke

var principalsCmd = &cobra.Command{
	Use:   "principals",
	Short: "List principals (trusted identity only)",
	Long: "List gateway principals. The token hash is never returned.\n\n" +
		theme.Dim.Render("Enrollment itself stays local: run `vaultgw enroll` as the\n") +
		theme.Dim.Render("gateway user (it requires a TTY and an unlocked store)."),
	Args: cobra.NoArgs,
	RunE: func(cmd *cobra.Command, args []string) error {
		c := gwClient()
		var rows []gw.Principal
		if err := spin.Run("reading principals", func() error {
			var e error
			rows, e = c.Principals()
			return e
		}); err != nil {
			return err
		}
		if !pretty() {
			return writeJSON(map[string]any{"principals": rows})
		}
		fmt.Println(theme.Title.Render("principals") +
			theme.Faint.Render(fmt.Sprintf("  %d", len(rows))))
		fmt.Println(theme.RuleLine(theme.Width() - 2))
		for _, p := range rows {
			state := theme.Ok.Render("active")
			if !p.Active {
				state = theme.Dim.Render("revoked/expired")
			}
			fmt.Printf("  %s  %s  %s  %s\n",
				theme.Entry.Render(p.ID),
				theme.Dim.Render(p.Kind),
				theme.Accent.Render(p.Tier),
				state)
		}
		return nil
	},
}

var revokeCmd = &cobra.Command{
	Use:   "revoke <name>",
	Short: "Revoke a principal (trusted identity only)",
	Long: "Revoke a principal and purge its capabilities. Requires a trusted\n" +
		"identity token.",
	Args: cobra.ExactArgs(1),
	RunE: func(cmd *cobra.Command, args []string) error {
		c := gwClient()
		if err := spin.Run("revoking "+args[0], func() error {
			return c.Revoke(args[0])
		}); err != nil {
			return err
		}
		if !pretty() {
			return writeJSON(map[string]any{"principal": args[0], "revoked": true})
		}
		fmt.Println(theme.Ok.Render("✓ ") + "revoked " + theme.Accent.Render(args[0]))
		return nil
	},
}

func init() {
	rootCmd.PersistentFlags().StringVar(&gwURL, "gw-url", "",
		"gateway admin URL (default $VAULT_GW_URL or http://127.0.0.1:8790)")
	rootCmd.PersistentFlags().StringVar(&identity, "identity", "",
		"vct_… identity token (prefer --identity-file: argv is world-readable)")
	rootCmd.PersistentFlags().StringVar(&identityFile, "identity-file", "",
		"file holding the vct_… identity token (0600)")

	rootCmd.AddCommand(
		tokenCmd,
		whoamiCmd,
		gwStatusCmd,
		pendingCmd,
		approveCmd,
		denyCmd,
		principalsCmd,
		revokeCmd,
	)
}
