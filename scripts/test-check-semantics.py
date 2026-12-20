import unittest
from check_semantics import check


class GraphTests(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(check("<svg><rect/></svg>"), 0)

    def test_forward(self):
        self.assertEqual(check("""<svg>
            <text data-dd-role="label" data-dd-for="e"/>
            <path data-dd-role="edge" data-dd-id="e" data-dd-from="a" data-dd-to="b"/>
            <g data-dd-role="node" data-dd-id="a" data-dd-parent="z"/>
            <rect data-dd-role="node" data-dd-id="b"/>
            <rect data-dd-role="zone" data-dd-id="z"/></svg>"""), 4)

    def test_errors(self):
        for body in [
            '<rect data-dd-role="node" data-dd-id="a" data-dd-id="b"/>',
            '<g data-dd-role="zone" data-dd-id="a" data-dd-parent="b"/>'
            '<g data-dd-role="zone" data-dd-id="b" data-dd-parent="a"/>',
            '<rect data-dd-role="zone" data-dd-id="z"/>'
            '<path data-dd-role="edge" data-dd-id="e" data-dd-from="z" data-dd-to="z"/>',
            '<rect data-dd-role="node"/>',
            '<rect data-dd-role="node" data-dd-id="a"/>' * 2,
            '<path data-dd-role="edge" data-dd-id="e" data-dd-to="x"/>',
            '<g data-dd-role="zone" data-dd-id="a" data-dd-parent="a"/>',
            '<text data-dd-role="label" data-dd-for="gone"/>',
        ]:
            with self.subTest(body=body), self.assertRaises(ValueError):
                check("<svg>" + body + "</svg>")


if __name__ == "__main__":
    unittest.main()
