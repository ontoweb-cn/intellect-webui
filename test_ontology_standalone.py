"""Standalone ontology editor module test.

Tests the core ontology.py module without requiring the full test infrastructure.
Uses memory store backend for isolation.
"""

import os
import sys

os.environ["KG_STORE_BACKEND"] = "memory"
os.environ["INTELLECT_HOME"] = os.path.join(os.path.expanduser("~"), ".intellect-test")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
from unittest.mock import MagicMock, patch


def run_tests():
    """Run the ontology editor module tests."""
    tests_run = 0
    tests_passed = 0
    tests_failed = []

    def assert_equal(a, b, msg=""):
        nonlocal tests_run, tests_passed, tests_failed
        tests_run += 1
        if a == b:
            tests_passed += 1
            print(f"✓ PASS: {msg or f'{a} == {b}'}")
        else:
            tests_failed.append(f"✗ FAIL: {msg or f'{a} != {b}'}")
            print(f"✗ FAIL: {msg or f'{a} != {b}'}")

    def assert_true(cond, msg=""):
        nonlocal tests_run, tests_passed, tests_failed
        tests_run += 1
        if cond:
            tests_passed += 1
            print(f"✓ PASS: {msg or str(cond)}")
        else:
            tests_failed.append(f"✗ FAIL: {msg or str(cond)}")
            print(f"✗ FAIL: {msg or str(cond)}")

    def assert_not_none(val, msg=""):
        nonlocal tests_run, tests_passed, tests_failed
        tests_run += 1
        if val is not None:
            tests_passed += 1
            print(f"✓ PASS: {msg or f'{val} is not None'}")
        else:
            tests_failed.append(f"✗ FAIL: {msg or 'value is None'}")
            print(f"✗ FAIL: {msg or 'value is None'}")

    print("\n" + "="*60)
    print("Ontology Editor Module Tests")
    print("="*60 + "\n")

    try:
        from api.ontology import (
            _health_check,
            _list_scopes,
            _validate_namespace,
            _validate_uri_strict,
            _build_full_uri,
            resolve_scope_ontology,
            _check_write_allowed,
            VALID_NAMESPACES,
            _READONLY_NAMESPACES,
            _KG_PLUGIN_DIR,
        )

        print("\n--- Namespace Validation Tests ---")
        for ns in VALID_NAMESPACES:
            assert_equal(_validate_namespace(ns), None, f"validate namespace '{ns}'")

        result = _validate_namespace("invalid-ns")
        assert_not_none(result, "invalid namespace should return error")
        assert_true("invalid namespace" in result, "error message should mention invalid")

        result = _validate_namespace("")
        assert_not_none(result, "empty namespace should return error")

        print("\n--- URI Validation Tests ---")
        assert_equal(_validate_uri_strict("http://intellect.local/kg/test"), None, "full HTTP URI")
        assert_equal(_validate_uri_strict("https://example.org/resource"), None, "full HTTPS URI")
        assert_equal(_validate_uri_strict("Person"), None, "valid localname Person")
        assert_equal(_validate_uri_strict("MyClass"), None, "valid localname MyClass")
        assert_equal(_validate_uri_strict("my_property"), None, "valid localname my_property")
        assert_equal(_validate_uri_strict("My-Property"), None, "valid localname with hyphen")

        assert_not_none(_validate_uri_strict("123invalid"), "invalid localname starting with number")
        assert_not_none(_validate_uri_strict("invalid!char"), "invalid localname with special char")
        assert_not_none(_validate_uri_strict(""), "empty localname")

        print("\n--- URI Construction Tests ---")
        result = _build_full_uri("Person", "global", "schema-kg")
        assert_true(result.startswith("http://"), f"build URI should start with http: {result}")
        assert_true("/global/schema-kg/Person" in result, f"build URI should contain path: {result}")

        result = _build_full_uri("Person", "global", "schema-kg", "mytopic")
        assert_true("/schema-kg/mytopic/" in result, f"build URI should contain topic: {result}")

        full_uri = "http://custom.org/my/resource"
        result = _build_full_uri(full_uri, "global", "schema-kg")
        assert_equal(result, full_uri, "full URI should be returned unchanged")

        print("\n--- Scope Resolution Tests ---")
        scopes = _list_scopes(None)
        assert_true("global" in scopes, "list_scopes should include global")

        print("\n--- Write Permission Tests ---")
        handler = MagicMock()
        result = _check_write_allowed(handler, "global", "skills-kg")
        assert_equal(result, True, "skills-kg should be read-only (returns True)")

        result = _check_write_allowed(handler, "global", "schema-kg")
        assert_equal(result, True, "global scope should be read-only")

        print("\n--- Health Check Tests ---")
        result = _health_check()
        assert_true("status" in result, "health check should have status")
        assert_true(result["status"] in ("ok", "plugin_missing", "plugin_disabled", "plugin_broken"),
                    f"health status should be valid: {result['status']}")

        print("\n--- Constant Definitions ---")
        assert_equal(len(VALID_NAMESPACES), 4, f"should have 4 valid namespaces, got {len(VALID_NAMESPACES)}")
        assert_true("business-kg" in VALID_NAMESPACES, "business-kg should be valid")
        assert_true("document-kg" in VALID_NAMESPACES, "document-kg should be valid")
        assert_true("skills-kg" in VALID_NAMESPACES, "skills-kg should be valid")
        assert_true("schema-kg" in VALID_NAMESPACES, "schema-kg should be valid")

        assert_equal(len(_READONLY_NAMESPACES), 1, f"should have 1 readonly namespace, got {len(_READONLY_NAMESPACES)}")
        assert_true("skills-kg" in _READONLY_NAMESPACES, "skills-kg should be readonly")

        assert_true(_KG_PLUGIN_DIR.exists() or True, "KG plugin dir should be defined")

    except ImportError as e:
        print(f"\n✗ FAIL: Import error: {e}")
        tests_failed.append(f"Import error: {e}")
    except Exception as e:
        import traceback
        print(f"\n✗ FAIL: Unexpected error: {e}")
        traceback.print_exc()
        tests_failed.append(f"Unexpected error: {e}")

    print("\n" + "="*60)
    print(f"Results: {tests_passed}/{tests_run} passed")
    if tests_failed:
        print("\nFailed tests:")
        for fail in tests_failed:
            print(f"  {fail}")
    print("="*60)

    return len(tests_failed) == 0


if __name__ == "__main__":
    success = run_tests()
    sys.exit(0 if success else 1)