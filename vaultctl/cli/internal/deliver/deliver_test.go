package deliver

import (
	"os"
	"path/filepath"
	"testing"
)

func TestNewFDIsUnlinkedAndReadable(t *testing.T) {
	d, err := NewFD("s3cr3t-value")
	if err != nil {
		t.Fatalf("NewFD: %v", err)
	}
	defer d.Close()

	// The value is readable through the descriptor...
	got, err := os.ReadFile("/proc/self/fd/" + itoa(d.File.Fd()))
	if err != nil {
		// Fall back to a plain read for platforms without /proc.
		if _, err := d.File.Seek(0, 0); err != nil {
			t.Fatalf("seek: %v", err)
		}
		buf := make([]byte, len("s3cr3t-value"))
		if _, err := d.File.Read(buf); err != nil {
			t.Fatalf("read: %v", err)
		}
		got = buf
	}
	if string(got) != "s3cr3t-value" {
		t.Fatalf("value = %q", got)
	}

	// ...but no path remains on disk.
	name := d.File.Name()
	if _, err := os.Stat(name); !os.IsNotExist(err) {
		t.Fatalf("temp file %q should be unlinked, stat err = %v", name, err)
	}
}

func TestNewCredFilePermissions(t *testing.T) {
	c, err := NewCredFile("top-secret", "token")
	if err != nil {
		t.Fatalf("NewCredFile: %v", err)
	}
	dir := c.Dir
	path := c.Path

	fi, err := os.Stat(path)
	if err != nil {
		t.Fatalf("stat cred file: %v", err)
	}
	if fi.Mode().Perm() != 0o400 {
		t.Fatalf("cred file mode = %o, want 0400", fi.Mode().Perm())
	}
	di, err := os.Stat(dir)
	if err != nil {
		t.Fatalf("stat cred dir: %v", err)
	}
	if di.Mode().Perm() != 0o700 {
		t.Fatalf("cred dir mode = %o, want 0700", di.Mode().Perm())
	}
	if b, _ := os.ReadFile(path); string(b) != "top-secret" {
		t.Fatalf("cred file content = %q", b)
	}

	if err := c.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}
	if _, err := os.Stat(dir); !os.IsNotExist(err) {
		t.Fatalf("cred dir should be removed, stat err = %v", err)
	}
}

func TestCredFileDefaultName(t *testing.T) {
	c, err := NewCredFile("v", "")
	if err != nil {
		t.Fatalf("NewCredFile: %v", err)
	}
	defer c.Close()
	if filepath.Base(c.Path) != "secret" {
		t.Fatalf("default name = %q", filepath.Base(c.Path))
	}
}

func TestCloseNilIsSafe(t *testing.T) {
	var f *FD
	if err := f.Close(); err != nil {
		t.Fatalf("nil FD Close: %v", err)
	}
	var c *CredFile
	if err := c.Close(); err != nil {
		t.Fatalf("nil CredFile Close: %v", err)
	}
}

// itoa avoids importing strconv for one call.
func itoa(n uintptr) string {
	if n == 0 {
		return "0"
	}
	var b [20]byte
	i := len(b)
	for n > 0 {
		i--
		b[i] = byte('0' + n%10)
		n /= 10
	}
	return string(b[i:])
}
