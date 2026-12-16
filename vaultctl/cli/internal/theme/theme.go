// Package theme holds the CLI's plain-text rendering helpers.
//
// Styles are identity renders: output is the same plain text on a terminal
// and in a pipe, so nothing here can leak escape codes into scripts, agent
// context, or transcripts. The Style type is retained so command call sites
// keep their declarative shape.
package theme

import (
	"os"
	"strconv"
	"strings"
)

// Style is a no-op text style: Render returns its input unchanged.
type Style struct{}

// Render returns s unchanged.
func (Style) Render(s string) string { return s }

// Width is retained for call-site compatibility; it has no effect.
func (Style) Width(w int) Style { return Style{} }

var (
	// Name is the product masthead.
	Name = Style{}

	// Title styles command titles.
	Title = Style{}

	// Dim is de-emphasized prose.
	Dim = Style{}

	// Faint is barely-there furniture.
	Faint = Style{}

	// Accent is the highlight.
	Accent = Style{}

	// Error styles failure output.
	Error = Style{}

	// Ok styles success confirmations.
	Ok = Style{}

	// Label styles key names in key/value views.
	Label = Style{}

	// Key styles keycaps in help text.
	Key = Style{}

	// Rule renders the divider.
	Rule = Style{}

	// Panel is retained for call-site compatibility.
	Panel = Style{}

	// Entry marks list items.
	Entry = Style{}

	// BulletDot is the list bullet.
	BulletDot = Style{}
)

// Banner returns the one-line masthead: name + tagline.
func Banner() string {
	return Name.Render("vaultctl") + "  " +
		Dim.Render("zero-knowledge credentials vault")
}

// RuleLine renders a horizontal rule of the given width.
func RuleLine(w int) string {
	if w < 8 {
		w = 8
	}
	return Rule.Render(strings.Repeat("─", w))
}

// Bullets renders a marked list of names.
func Bullets(names []string) string {
	if len(names) == 0 {
		return Dim.Render("no entries yet — add one with ") +
			Key.Render("vaultctl set <name> <value>")
	}
	var b strings.Builder
	for i, n := range names {
		if i > 0 {
			b.WriteString("\n")
		}
		b.WriteString(BulletDot.Render("◆"))
		b.WriteString("  ")
		b.WriteString(Entry.Render(n))
	}
	return b.String()
}

// Width returns the terminal width from $COLUMNS, or 80 as a fallback.
func Width() int {
	if v := os.Getenv("COLUMNS"); v != "" {
		if n, err := strconv.Atoi(v); err == nil && n > 0 {
			return n
		}
	}
	return 80
}
