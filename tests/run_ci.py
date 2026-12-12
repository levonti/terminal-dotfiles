"""Run normal discovery, requiring every integration test to run in CI."""

import sys
import unittest


# Keep sentinels for critical paths even if a module falls out of discovery.
REQUIRED = {
    "test_kitty_tabs.CommandPrivacyTests.test_interactive_shell_metadata_and_foreground_process",
    "test_kube_environment.CliTests.test_namespace_must_be_text_if_present",
    "test_kubie_cycle.RealKubieCycleTests.test_context_htop_exit_namespace_and_reentry",
    "test_install.InstallerTests.test_read_only_parent_fails_before_moving_originals",
    "test_installation_doctor.InstallationTests.test_three_noninteractive_installs_with_local_settings_and_runtime",
    "test_installation_doctor.InstallationTests.test_doctor_optional_components_and_required_errors",
    "test_kube_prompt.KubePromptTests.test_one_resolution_per_prompt",
    "test_starship_prompt.StarshipPromptTests.test_bash_refreshes_kubie_prompt_and_preserves_user_hook",
    "test_zsh_history.ZshHistoryTests.test_history_is_shared_before_exit_and_restored_on_startup",
    "test_shell_integration.CompletionTests.test_tab_with_and_without_packaged_completion",
    "test_shell_integration.CompletionTests.test_startup_without_kubectl",
    "test_shell_integration.SSHTests.test_local_client_arguments_term_and_status",
}


class CIResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.missing = REQUIRED.copy()

    def addSuccess(self, test):
        self.missing.discard(test.id())
        super().addSuccess(test)

    def printErrors(self):
        super().printErrors()
        for name in sorted(self.missing):
            self.stream.writeln(f"Required test did not pass: {name}")
        if self.skipped:
            self.stream.writeln("Skipped tests are not allowed in CI.")

    def wasSuccessful(self):
        return super().wasSuccessful() and not self.skipped and not self.missing


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.discover("tests")
    result = unittest.TextTestRunner(verbosity=2, resultclass=CIResult).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
