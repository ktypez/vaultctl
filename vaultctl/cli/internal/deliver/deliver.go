// Package deliver hands a secret to a child process without putting it in the
// environment (docs/gateway.md §9):
//
//   - FD: an anonymous (unlinked) file the child reads through an inherited
//     descriptor (ExtraFiles[0] → child fd 3).
//   - CredFile: a 0400 file inside a fresh 0700 directory.
//
// Both mirror systemd's LoadCredential=: the child gets a descriptor or a path,
// never the value itself, so nothing leaks through `ps e`, /proc/<pid>/environ,
// shell history or a transcript.
package deliver

import (
	"os"
	"path/filepath"
)

// FD is an anonymous file ready to pass as cmd.ExtraFiles[0] (child fd 3).
type FD struct {
	File *os.File
}

// NewFD writes value to a 0600 temp file, unlinks it immediately (the open
// descriptor stays valid but no path remains on disk) and rewinds to the start.
// Close it after the child exits.
func NewFD(value string) (*FD, error) {
	f, err := os.CreateTemp("", "vaultctl-fd-*")
	if err != nil {
		return nil, err
	}
	// Unlink now: only the descriptor keeps the data reachable.
	_ = os.Remove(f.Name())
	if err := f.Chmod(0o600); err != nil {
		f.Close()
		return nil, err
	}
	if _, err := f.WriteString(value); err != nil {
		f.Close()
		return nil, err
	}
	if _, err := f.Seek(0, 0); err != nil {
		f.Close()
		return nil, err
	}
	return &FD{File: f}, nil
}

// Close closes the descriptor.
func (d *FD) Close() error {
	if d == nil || d.File == nil {
		return nil
	}
	return d.File.Close()
}

// CredFile is a 0400 file inside a private 0700 directory.
type CredFile struct {
	Dir  string
	Path string
}

// NewCredFile writes value to name inside a fresh 0700 dir with 0400 mode.
// Close removes the whole directory.
func NewCredFile(value, name string) (*CredFile, error) {
	if name == "" {
		name = "secret"
	}
	dir, err := os.MkdirTemp("", "vaultctl-cred-*") // MkdirTemp is already 0700
	if err != nil {
		return nil, err
	}
	if err := os.Chmod(dir, 0o700); err != nil {
		os.RemoveAll(dir)
		return nil, err
	}
	path := filepath.Join(dir, name)
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o400)
	if err != nil {
		os.RemoveAll(dir)
		return nil, err
	}
	if _, err := f.WriteString(value); err != nil {
		f.Close()
		os.RemoveAll(dir)
		return nil, err
	}
	if err := f.Close(); err != nil {
		os.RemoveAll(dir)
		return nil, err
	}
	return &CredFile{Dir: dir, Path: path}, nil
}

// Close removes the credential directory and file.
func (c *CredFile) Close() error {
	if c == nil || c.Dir == "" {
		return nil
	}
	return os.RemoveAll(c.Dir)
}
