#!/usr/bin/env python3
"""
Test runner for Python SDK with comprehensive testing options
"""

import subprocess
import sys
import argparse
import os


def run_command(cmd):
    """Run a command and fail if it exits unsuccessfully."""
    print(f"Running: {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, check=True)


def install_dependencies():
    """Install test dependencies"""
    print("📦 Installing test dependencies...")
    run_command([sys.executable, "-m", "pip", "install", "-r", "test_requirements.txt"])


def run_unit_tests():
    """Run unit tests only"""
    print("🧪 Running unit tests...")
    run_command(
        [
            sys.executable,
            "-m",
            "pytest",
            "test_anomaly_client.py",
            "-v",
            "--tb=short",
            "-m",
            "not integration",
        ]
    )


def run_integration_tests():
    """Run integration tests (requires running data collector)"""
    print("🔗 Running integration tests...")
    run_command(
        [
            sys.executable,
            "-m",
            "pytest",
            "test_anomaly_client.py",
            "-v",
            "--tb=short",
            "-m",
            "integration",
        ]
    )


def run_all_tests():
    """Run all tests"""
    print("🚀 Running all tests...")
    run_command(
        [sys.executable, "-m", "pytest", "test_anomaly_client.py", "-v", "--tb=short", "-m", ""]
    )


def run_coverage():
    """Run tests with coverage report"""
    print("📊 Running tests with coverage...")
    run_command(
        [
            sys.executable,
            "-m",
            "coverage",
            "run",
            "-m",
            "pytest",
            "test_anomaly_client.py",
            "-v",
        ]
    )
    run_command([sys.executable, "-m", "coverage", "report"])
    run_command([sys.executable, "-m", "coverage", "html"])
    print("📈 Coverage report generated in htmlcov/")


def test_example_usage():
    """Test the example usage in the SDK"""
    print("💡 Testing example usage...")
    try:
        # Try to import and create client
        from anomaly_client import AnomalyClient

        client = AnomalyClient("http://localhost:4000", api_key="test-key")
        print("✅ SDK imports and initializes correctly")

    except ImportError as e:
        print(f"❌ Import error: {e}")
        return False

    return True


def main():
    parser = argparse.ArgumentParser(description="Test runner for Python SDK")
    parser.add_argument("--install", action="store_true", help="Install dependencies")
    parser.add_argument("--unit", action="store_true", help="Run unit tests only (default)")
    parser.add_argument(
        "--integration", action="store_true", help="Run integration tests against ANOMALY_COLLECTOR_URL"
    )
    parser.add_argument(
        "--coverage", action="store_true", help="Run unit tests with coverage report"
    )
    parser.add_argument("--example", action="store_true", help="Test example usage")
    parser.add_argument("--all", action="store_true", help="Run unit and integration tests")

    args = parser.parse_args()

    # Change to script directory
    os.chdir(os.path.dirname(os.path.abspath(__file__)))

    if args.install:
        install_dependencies()

    if args.unit:
        run_unit_tests()
    elif args.integration:
        run_integration_tests()
    elif args.coverage:
        run_coverage()
    elif args.example:
        if not test_example_usage():
            sys.exit(1)
    elif args.all:
        run_all_tests()
    else:
        run_unit_tests()


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
