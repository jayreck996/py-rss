#!/usr/bin/env python3
"""Load remote py-rss paths and expose them to GitHub Actions."""

import os
import re
import sys
from pathlib import PurePosixPath, Path

try:
    import yaml
except ImportError:
    import subprocess

    subprocess.check_call([sys.executable, "-m", "pip", "install", "pyyaml", "-q"])
    import yaml


CONFIG_DIR = Path(os.environ.get("RSS_CONFIG_DIR", "YML/.github/actions/PY-RSS"))
SOURCE_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def validate_relative_path(value: str, prefix: str, label: str) -> str:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"{label} must be a relative path without '..': {value}")
    if not path.parts or path.parts[0] != prefix:
        raise ValueError(f"{label} must be inside {prefix}/: {value}")
    return value


VALID_STEP1_HANDLERS = {
    "anthropic_api", "openai_rss", "coinbase_playwright", "nintendo_playwright", "binance_api",
    "minecraft_playwright",
}
VALID_STEP2_HANDLERS = {"generate_rss"}


def load_configs() -> tuple[dict, dict, dict]:
    paths = sorted(CONFIG_DIR.glob("*/YML.yml"))

    if not paths:
        raise ValueError(f"No config files found in {CONFIG_DIR}/")

    xml_config = None
    merged_feeds: dict = {}
    feed_steps: dict = {}

    for config_path in paths:
        with config_path.open(encoding="utf-8") as handle:
            doc = yaml.safe_load(handle)

        config = doc.get("config", {})
        xml = config.get("repositories", {}).get("xml", {})
        if xml_config is None:
            xml_config = xml
        elif xml != xml_config:
            raise ValueError(f"Inconsistent xml repository config in {config_path}")

        merged_feeds.update(config.get("feeds", {}))

        steps = doc.get("steps", [])
        source = next(iter(config.get("feeds", {})), None)
        if source and steps:
            feed_steps[source] = steps

    return xml_config, merged_feeds, feed_steps


def load_outputs() -> dict[str, str]:
    xml, feeds, feed_steps = load_configs()

    repository = xml.get("name", "")
    checkout_path = xml.get("checkout_path", "")
    checkout = PurePosixPath(checkout_path)
    if repository.count("/") != 1:
        raise ValueError("config.repositories.xml.name must be owner/repository")
    if checkout.is_absolute() or len(checkout.parts) != 1 or ".." in checkout.parts:
        raise ValueError("config.repositories.xml.checkout_path must be one relative directory")

    outputs = {
        "xml_repository": repository,
        "xml_checkout_path": checkout_path,
    }
    feed_paths = []
    feed_sources = []
    if not feeds:
        raise ValueError("config.feeds must contain at least one feed")
    for source, feed in feeds.items():
        if not SOURCE_RE.fullmatch(source):
            raise ValueError(f"Invalid feed key: {source}")
        output = validate_relative_path(feed.get("output", ""), checkout_path, f"{source}.output")
        pages_name = feed.get("pages_name", "")
        if PurePosixPath(pages_name).name != pages_name or not pages_name.endswith(".xml"):
            raise ValueError(f"{source}.pages_name must be one XML filename")
        outputs[f"{source}_feed_path"] = output
        outputs[f"{source}_pages_name"] = pages_name

        listing_url = feed.get("listing_url", "")
        if listing_url and not listing_url.startswith("https://"):
            raise ValueError(f"{source}.listing_url must start with https://")
        outputs[f"{source}_listing_url"] = listing_url

        channel = feed.get("channel", {})
        for key in ("title", "link", "description", "self_href"):
            value = channel.get(key, "")
            if not isinstance(value, str):
                raise ValueError(f"{source}.channel.{key} must be a string")
            outputs[f"{source}_channel_{key}"] = value

        window_days = feed.get("window_days", 7)
        if not isinstance(window_days, int) or window_days < 1:
            raise ValueError(f"{source}.window_days must be a positive integer")
        outputs[f"{source}_window_days"] = str(window_days)

        steps = feed_steps.get(source, [])
        step1_handler = ""
        step2_handler = ""
        for step in steps:
            sid = step.get("id", "")
            handler = step.get("handler", "")
            if sid == "step-1":
                if handler not in VALID_STEP1_HANDLERS:
                    raise ValueError(f"{source} step-1 handler '{handler}' is not recognised")
                step1_handler = handler
            elif sid == "step-2":
                if handler not in VALID_STEP2_HANDLERS:
                    raise ValueError(f"{source} step-2 handler '{handler}' is not recognised")
                step2_handler = handler
        outputs[f"{source}_step1_handler"] = step1_handler
        outputs[f"{source}_step2_handler"] = step2_handler

        feed_paths.append(output)
        feed_sources.append(source)

    outputs["feed_paths"] = " ".join(feed_paths)
    outputs["feed_sources"] = " ".join(feed_sources)
    return outputs


def emit(outputs: dict[str, str]) -> None:
    github_output = os.environ.get("GITHUB_OUTPUT")
    github_env = os.environ.get("GITHUB_ENV")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as handle:
            for key, value in outputs.items():
                handle.write(f"{key}={value}\n")
    if github_env:
        with open(github_env, "a", encoding="utf-8") as handle:
            for key, value in outputs.items():
                handle.write(f"{key}={value}\n")           # lowercase for ${{ env.key }}
                handle.write(f"{key.upper()}={value}\n")  # uppercase for shell and Python
    if not github_output:
        for key, value in outputs.items():
            print(f"{key}={value}")


if __name__ == "__main__":
    emit(load_outputs())
