import unittest
from unittest.mock import patch

from injector_core import kafka_offsets
from injector_core.registry import RegistryError


class KafkaOffsetsTests(unittest.TestCase):
    def test_capture_reads_exact_topic_and_rejects_generation_change(self):
        first = "Topic: orders.vdc\tTopicId: BR5h9iiKTXqOQqAZprVGqQ\tPartitionCount: 2\tReplicationFactor: 1\n"
        second = first.replace("BR5h9iiKTXqOQqAZprVGqQ", "XR5h9iiKTXqOQqAZprVGqQ")
        positions = "orders.vdc:1:18\norders.vdc:0:6\n"
        with patch.object(kafka_offsets.runtime, "_podman", side_effect=[first, positions, first]) as podman:
            result = kafka_offsets._read_topic("owned", "orders.vdc", 9092, "apache")
        self.assertEqual(result, ("BR5h9iiKTXqOQqAZprVGqQ", [6, 18]))
        self.assertEqual(podman.call_args_list[1].args[0],
                         ["exec", "owned", "/opt/kafka/bin/kafka-get-offsets.sh", "--bootstrap-server",
                          "127.0.0.1:9092", "--topic", r"^orders\.vdc$", "--time", "-1"])
        with patch.object(kafka_offsets.runtime, "_podman", side_effect=[first, positions, second]):
            with self.assertRaisesRegex(RegistryError, "topic changed"):
                kafka_offsets._read_topic("owned", "orders.vdc", 9092, "apache")
        with self.assertRaisesRegex(RegistryError, "every partition"):
            kafka_offsets._offsets("orders.vdc:1:18", "orders.vdc", 2)

    def test_offset_comparison_rejects_regression_and_changed_container(self):
        record = {"containerId": "same", "containerStartedAt": "same", "topicId": "same", "offsets": [6, 18]}
        comparison = kafka_offsets._compare(record, {**record, "offsets": [8, 19]})
        self.assertEqual(comparison, {"status": "compared", "partitionAdvances": [2, 1], "totalAdvance": 3})
        for update in ({"offsets": [3, 19]}, {"offsets": [6]}, {"containerStartedAt": "restarted"},
                       {"topicId": "recreated"}):
            self.assertEqual(kafka_offsets._compare(record, {**record, **update})["status"], "inconclusive")

    def test_sampling_limits_reads_and_excludes_records_beyond_the_checkpoint(self):
        with patch.object(kafka_offsets, "_query", return_value="Offset:8\t\nOffset:12\t\n") as query:
            sample = kafka_offsets._sample_records("owned", "orders", 9092, "apache", 2, 8, 11, 2)
        self.assertEqual((sample["offsets"], sample["status"]), ([8], "partial"))
        args = query.call_args.args
        self.assertIn("enable.auto.commit=false", args)
        self.assertIn("isolation.level=read_committed", args)
        self.assertIn("print.value=false", args)
        self.assertEqual(args[args.index("--max-messages") + 1], "2")
