package cmd

func init() {
	deleteCmd.Flags().BoolVarP(&force, "force", "f", false, "skip the confirmation prompt")
	setCmd.Flags().BoolVar(&setStdin, "stdin", false, "read the value from stdin instead of argv or a prompt")
	execCmd.Flags().StringVar(&execEnv, "env", "", "environment variable name to inject (default: the entry name)")
	execCmd.Flags().StringVar(&execFD, "fd", "",
		"pass the value on inherited fd 3; e.g. --fd TOKEN (env TOKEN holds only \"3\")")
	execCmd.Flags().StringVar(&execCredFile, "credfile", "",
		"write a 0400 credential file; the named env var holds only its path")
}
