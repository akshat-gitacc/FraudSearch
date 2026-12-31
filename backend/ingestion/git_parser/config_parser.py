import configparser
import json
import re
import shlex
import tomllib


import yaml


def parse_json_config(content: str) -> dict:
    if not content.strip():
        return {"parsed": []}
    try:
        data = json.loads(content)
        return {"parsed": data}
    except json.JSONDecodeError:
        # Repository result and metrics files are sometimes JSON Lines or
        # contain trailing output. Preserve the text so they remain available
        # to extraction instead of marking the entire repository parse failed.
        lines = []
        for line in content.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                lines.append(json.loads(stripped))
            except json.JSONDecodeError:
                lines.append(stripped)
        if lines:
            return {"parsed": lines}
        raise


def parse_toml_config(content: str) -> dict:
    data = tomllib.loads(content)
    return {"parsed": data}


def parse_ini_config(content: str) -> dict:
    parser = configparser.ConfigParser()
    parser.read_string(content)
    return {
        "parsed": {
            section: dict(parser[section])
            for section in parser.sections()
        }
    }


def parse_yaml_config(content: str) -> dict:
    return {"parsed": yaml.safe_load(content)}


def parse_shell_script(content: str) -> dict:
    commands = []
    parameters = []
    env_vars = {}
    joined = re.sub(r"\\\r?\n", " ", content)

    for line in joined.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("export "):
            assignment = stripped[len("export "):].strip()
            if "=" in assignment:
                key, value = assignment.split("=", 1)
                env_vars[key.strip()] = value.strip().strip("'\"")
            continue

        try:
            tokens = shlex.split(stripped)
        except ValueError:
            tokens = stripped.split()

        if not tokens:
            continue

        flags = {}
        index = 0
        while index < len(tokens):
            token = tokens[index]
            if token.startswith("--"):
                if "=" in token:
                    flag, value = token.split("=", 1)
                    flags[flag] = value
                elif index + 1 < len(tokens) and not tokens[index + 1].startswith("-"):
                    flags[token] = tokens[index + 1]
                    index += 1
                else:
                    flags[token] = True
            index += 1

        if flags:
            parameters.append({"command": stripped, "flags": flags})
        if tokens[0] in {"python", "python3", "torchrun", "accelerate", "bash", "sh"}:
            commands.append(stripped)

    return {
        "env_vars": env_vars,
        "commands": commands,
        "parameters": parameters,
    }


def parse_requirements(content: str) -> dict:
    dependencies = []
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        dependencies.append(stripped)
    return {"dependencies": dependencies}


def parse_markdown(content: str) -> dict:
    headings = []
    code_blocks = []
    in_block = False
    current_block = []

    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            if in_block:
                code_blocks.append("\n".join(current_block))
                current_block = []
                in_block = False
            else:
                in_block = True
            continue
        if in_block:
            current_block.append(line)
            continue
        if stripped.startswith("#"):
            headings.append(stripped)

    return {
        "headings": headings,
        "code_blocks": code_blocks,
    }


def parse_config_file(config_data: dict) -> dict:
    result = {
        "relative_path": config_data.get("relative_path"),
        "file_type": config_data.get("file_type"),
        "read_successfully": config_data.get("read_successfully", False),
        "extraction_successfully": False,
        "error": None,
        "extracted_data": None,
    }

    if not result["read_successfully"]:
        result["error"] = config_data.get("error", "Config file could not be read.")
        return result

    content = config_data.get("content")
    if content is None:
        result["error"] = "Config content is missing."
        return result

    file_type = (result["file_type"] or "").lower()

    try:
        if file_type == "json":
            result["extracted_data"] = parse_json_config(content)
        elif file_type == "toml":
            result["extracted_data"] = parse_toml_config(content)
        elif file_type in {"cfg", "ini"}:
            result["extracted_data"] = parse_ini_config(content)
        elif file_type in {"yaml", "yml"}:
            result["extracted_data"] = parse_yaml_config(content)
        elif file_type == "sh":
            result["extracted_data"] = parse_shell_script(content)
        elif file_type == "txt":
            result["extracted_data"] = parse_requirements(content)
        elif file_type == "md":
            result["extracted_data"] = parse_markdown(content)
        else:
            result["error"] = f"Unsupported config file type: {file_type}"
            return result

        result["extraction_successfully"] = True
    except Exception as error:
        result["error"] = {
            "type": type(error).__name__,
            "message": str(error),
        }

    return result
