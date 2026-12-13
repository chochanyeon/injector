import json
import unittest
from unittest.mock import patch
from uuid import UUID

from injector_core.registry import RegistryError
from verifier.change_verification import Cancelled
from verifier.migration_verification import LABEL, disposable_database, migration_state


class MigrationVerificationTests(unittest.TestCase):
    def test_database_cleanup_checks_labels_even_when_the_check_is_cancelled(self):
        token = UUID(int=1).hex
        name = f"injector-migration-{token}"
        container = "a" * 64
        commands, records = [], []

        def podman(args, **options):
            commands.append(args)
            if args[:2] == ["volume", "create"]:
                return name
            if args[:2] == ["volume", "inspect"]:
                return json.dumps([{"Name": name, "Labels": {LABEL: token}}])
            if args[0] == "create":
                return container
            if args[0] == "port":
                return "127.0.0.1:12345"
            return ""

        def inspect(ids):
            self.assertEqual(ids, [container])
            return iter([{"Id": container, "Config": {"Labels": {LABEL: token}}}])

        with patch("verifier.migration_verification.uuid4", side_effect=[UUID(int=1), UUID(int=2)]), \
                patch("verifier.migration_verification._podman_identity", return_value="engine"), \
                patch("verifier.migration_verification._podman", side_effect=podman), \
                patch("verifier.migration_verification._podman_inspect", side_effect=inspect):
            with self.assertRaises(Cancelled):
                with disposable_database(lambda: None, records.append) as env:
                    self.assertEqual(env["VERIFIER_DATABASE_URL"], "jdbc:postgresql://127.0.0.1:12345/verifier")
                    raise Cancelled()
        self.assertEqual(records[-1]["cleanup"], "removed")
        self.assertEqual(commands[-3:], [["rm", "--force", container], ["volume", "inspect", name],
                                        ["volume", "rm", name]])

    def test_unowned_volume_is_neither_used_nor_removed(self):
        identifier = UUID(int=1)
        name = f"injector-migration-{identifier.hex}"
        inspection = json.dumps([{"Name": name, "Labels": {LABEL: "foreign"}}])
        with patch("verifier.migration_verification.uuid4", return_value=identifier), \
                patch("verifier.migration_verification._podman_identity", return_value="engine"), \
                patch("verifier.migration_verification._podman", side_effect=[name, inspection, inspection]) as podman:
            with self.assertRaisesRegex(RegistryError, "volume ownership"):
                with disposable_database(lambda: None, lambda state: None):
                    self.fail("an unowned volume must not be mounted")
        self.assertEqual([call.args[0][:2] for call in podman.call_args_list],
                         [["volume", "create"], ["volume", "inspect"], ["volume", "inspect"]])

    def test_summary_accepts_only_counts_and_boolean_invariants(self):
        state = {"version": "2", "rows": {"customers": 4}, "invariants": {"duplicate": True}}
        self.assertEqual(migration_state(state), state)
        with self.assertRaisesRegex(ValueError, "row counts"):
            migration_state({**state, "rows": {"customers": True}})
