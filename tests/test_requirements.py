"""Prevent release/documentation text from corrupting pip input files."""
import unittest
from pathlib import Path
from pip._vendor.packaging.requirements import Requirement


class RequirementsTests(unittest.TestCase):
    def test_both_dependency_lists_are_valid_pip_requirements(self):
        root=Path(__file__).resolve().parents[1]
        for name in ('requirements.txt','requirements-vl.txt'):
            entries=[line.strip() for line in (root/name).read_text().splitlines()
                     if line.strip() and not line.lstrip().startswith('#')]
            self.assertTrue(entries)
            for line in entries:
                with self.subTest(file=name,requirement=line):
                    Requirement(line)
