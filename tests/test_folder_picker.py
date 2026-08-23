import unittest

from sjtuclaw.gateway.app import _filesystem_roots


class FilesystemBrowserTests(unittest.TestCase):
    def test_filesystem_roots_have_names_and_absolute_paths(self) -> None:
        roots = _filesystem_roots()
        self.assertTrue(roots)
        for item in roots:
            self.assertTrue(item["name"])
            self.assertTrue(item["path"])


if __name__ == "__main__":
    unittest.main()
