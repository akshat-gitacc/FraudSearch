import ast
import json

from pathlib import Path

try:
    from .config_parser import parse_config_file
except ImportError:
    from config_parser import parse_config_file

PARSER_VERSION = "1.5"

VERBOSE_CATEGORIES = {
    "variable_references",
    "attributes",
    "statements",
    "literal_values",
}


def get_source(node, source):
    if node is None:
        return None
    return ast.get_source_segment(source, node)


def get_location(node):
    return {
        "start_line": getattr(node, "lineno", None),
        "start_column": getattr(node, "col_offset", None),
        "end_line": getattr(node, "end_lineno", None),
        "end_column": getattr(node, "end_col_offset", None),
    }


def get_node_type(node):
    return type(node).__name__


def get_context(node):
    context = getattr(node, "ctx", None)
    if context is None:
        return None
    return get_node_type(context)


def annotation_structure(node, source):
    if node is None:
        return None

    structure = {
        "node_type": get_node_type(node),
        "source": get_source(node, source),
    }

    if isinstance(node, ast.Name):
        structure["name"] = node.id
    elif isinstance(node, ast.Attribute):
        structure["attribute"] = node.attr
        structure["value"] = annotation_structure(node.value, source)
    elif isinstance(node, ast.Subscript):
        structure["value"] = annotation_structure(node.value, source)
        structure["slice"] = annotation_structure(node.slice, source)
    elif isinstance(node, (ast.Tuple, ast.List)):
        structure["elements"] = [
            annotation_structure(element, source) for element in node.elts
        ]
    elif isinstance(node, ast.BinOp):
        structure["operator"] = get_node_type(node.op)
        structure["left"] = annotation_structure(node.left, source)
        structure["right"] = annotation_structure(node.right, source)
    elif isinstance(node, ast.Constant):
        structure["value"] = repr(node.value)

    return structure


def build_parameter(arg, category, default, source):
    return {
        "name": arg.arg,
        "category": category,
        "annotation": get_source(arg.annotation, source),
        "annotation_structure": annotation_structure(arg.annotation, source),
        "default": get_source(default, source),
    }


def get_parameters(arguments, source):
    parameters = []

    positional = arguments.posonlyargs + arguments.args
    defaults = [None] * (len(positional) - len(arguments.defaults)) + list(arguments.defaults)

    for index, arg in enumerate(positional):
        category = (
            "positional_only"
            if index < len(arguments.posonlyargs)
            else "positional_or_keyword"
        )
        parameters.append(build_parameter(arg, category, defaults[index], source))

    if arguments.vararg:
        parameters.append(build_parameter(arguments.vararg, "vararg", None, source))

    for arg, default in zip(arguments.kwonlyargs, arguments.kw_defaults):
        parameters.append(build_parameter(arg, "keyword_only", default, source))

    if arguments.kwarg:
        parameters.append(build_parameter(arguments.kwarg, "kwarg", None, source))

    return parameters


class PythonExtractionVisitor(ast.NodeVisitor):

    def __init__(self, source, include_verbose=False):
        self.source = source
        self.include_verbose = include_verbose
        self.scope = []
        self.skipped_constants = set()
        self.extracted = {
            "functions": [],
            "classes": [],
            "decorators": [],
            "imports": [],
            "assignments": [],
            "subscripts": [],
            "numerical_literals": [],
            "function_calls": [],
            "return_statements": [],
            "expressions": [],
            "control_structures": [],
            "comprehensions": [],
            "lambdas": [],
            "exception_handling": [],
            "assertions": [],
            "raises": [],
            "yields": [],
            "awaits": [],
            "match_statements": [],
            "scope_declarations": [],
        }
        if include_verbose:
            for category in sorted(VERBOSE_CATEGORIES):
                self.extracted[category] = []

    def text(self, node):
        return get_source(node, self.source)

    def current_scope(self):
        return list(self.scope)

    def add_record(self, category, node, **extra):
        if category not in self.extracted:
            return
        record = {
            "node_type": get_node_type(node),
            "scope": self.current_scope(),
            "location": get_location(node),
            **extra,
        }
        if self.include_verbose:
            record["source"] = self.text(node)
        self.extracted[category].append(record)

    def literal_record(self, node, value):
        record = {
            "node_type": get_node_type(node),
            "scope": self.current_scope(),
            "location": get_location(node),
            "value": repr(value),
            "value_type": type(value).__name__,
        }
        if self.include_verbose:
            record["source"] = self.text(node)
        return record

    @staticmethod
    def is_number(value):
        return isinstance(value, (int, float, complex)) and not isinstance(value, bool)

    def visit_nodes(self, nodes):
        for node in nodes:
            if node is not None:
                self.visit(node)

    def visit_body(self, name, body):
        self.scope.append(name)
        for statement in body:
            self.visit(statement)
        self.scope.pop()

    def record_decorators(self, node):
        for decorator in node.decorator_list:
            self.add_record(
                "decorators",
                decorator,
                decorated_name=node.name,
                decorated_type=get_node_type(node),
            )

    def visit_FunctionDef(self, node):
        self.extract_function(node, is_async=False)

    def visit_AsyncFunctionDef(self, node):
        self.extract_function(node, is_async=True)

    def extract_function(self, node, is_async):
        self.add_record(
            "functions",
            node,
            name=node.name,
            is_async=is_async,
            docstring=ast.get_docstring(node),
            parameters=get_parameters(node.args, self.source),
            return_annotation=self.text(node.returns),
            return_annotation_structure=annotation_structure(node.returns, self.source),
            decorators=[self.text(decorator) for decorator in node.decorator_list],
        )
        self.record_decorators(node)
        self.visit_nodes(node.decorator_list)
        self.visit(node.args)
        self.visit_nodes([node.returns])
        self.visit_body(node.name, node.body)

    def visit_ClassDef(self, node):
        self.add_record(
            "classes",
            node,
            name=node.name,
            docstring=ast.get_docstring(node),
            bases=[self.text(base) for base in node.bases],
            keywords=[
                {"name": keyword.arg, "value": self.text(keyword.value)}
                for keyword in node.keywords
            ],
            decorators=[self.text(decorator) for decorator in node.decorator_list],
        )
        self.record_decorators(node)
        self.visit_nodes(node.decorator_list)
        self.visit_nodes(node.bases)
        self.visit_nodes(node.keywords)
        self.visit_body(node.name, node.body)

    def visit_Import(self, node):
        self.add_record(
            "imports",
            node,
            import_type="import",
            names=[{"module": alias.name, "alias": alias.asname} for alias in node.names],
        )
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        self.add_record(
            "imports",
            node,
            import_type="from",
            module=node.module,
            level=node.level,
            names=[{"name": alias.name, "alias": alias.asname} for alias in node.names],
        )
        self.generic_visit(node)

    def visit_Assign(self, node):
        self.add_record(
            "assignments",
            node,
            assignment_type="assignment",
            targets=[self.text(target) for target in node.targets],
            value=self.text(node.value),
        )
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        self.add_record(
            "assignments",
            node,
            assignment_type="annotated_assignment",
            target=self.text(node.target),
            annotation=self.text(node.annotation),
            annotation_structure=annotation_structure(node.annotation, self.source),
            value=self.text(node.value),
        )
        self.generic_visit(node)

    def visit_AugAssign(self, node):
        self.add_record(
            "assignments",
            node,
            assignment_type="augmented_assignment",
            target=self.text(node.target),
            operator=get_node_type(node.op),
            value=self.text(node.value),
        )
        self.generic_visit(node)

    def visit_NamedExpr(self, node):
        self.add_record(
            "assignments",
            node,
            assignment_type="named_expression",
            target=self.text(node.target),
            value=self.text(node.value),
        )
        self.generic_visit(node)

    def visit_Name(self, node):
        self.add_record(
            "variable_references",
            node,
            name=node.id,
            context=get_context(node),
        )
        self.generic_visit(node)

    def visit_Attribute(self, node):
        self.add_record(
            "attributes",
            node,
            attribute=node.attr,
            value=self.text(node.value),
            context=get_context(node),
        )
        self.generic_visit(node)

    def visit_Subscript(self, node):
        self.add_record(
            "subscripts",
            node,
            value=self.text(node.value),
            index=self.text(node.slice),
            context=get_context(node),
        )
        self.generic_visit(node)

    def visit_Constant(self, node):
        if id(node) in self.skipped_constants:
            return

        record = self.literal_record(node, node.value)
        if "literal_values" in self.extracted:
            self.extracted["literal_values"].append(record)

        if self.is_number(node.value):
            self.extracted["numerical_literals"].append(dict(record))

    def visit_UnaryOp(self, node):
        self.add_record(
            "expressions",
            node,
            expression_type="unary",
            operator=get_node_type(node.op),
            operand=self.text(node.operand),
        )

        if (
            isinstance(node.op, (ast.USub, ast.UAdd))
            and isinstance(node.operand, ast.Constant)
            and self.is_number(node.operand.value)
        ):
            value = (
                -node.operand.value
                if isinstance(node.op, ast.USub)
                else node.operand.value
            )
            record = self.literal_record(node, value)
            if "literal_values" in self.extracted:
                self.extracted["literal_values"].append(record)
            self.extracted["numerical_literals"].append(dict(record))
            self.skipped_constants.add(id(node.operand))

        self.generic_visit(node)

    def visit_Call(self, node):
        self.add_record(
            "function_calls",
            node,
            callable=self.text(node.func),
            positional_arguments=[self.text(arg) for arg in node.args],
            keyword_arguments=[
                {"name": keyword.arg, "value": self.text(keyword.value)}
                for keyword in node.keywords
            ],
        )
        self.generic_visit(node)

    def visit_Return(self, node):
        self.add_record(
            "return_statements",
            node,
            value=self.text(node.value),
        )
        self.generic_visit(node)

    def visit_Yield(self, node):
        self.add_record(
            "yields",
            node,
            yield_type="yield",
            value=self.text(node.value),
        )
        self.generic_visit(node)

    def visit_YieldFrom(self, node):
        self.add_record(
            "yields",
            node,
            yield_type="yield_from",
            value=self.text(node.value),
        )
        self.generic_visit(node)

    def visit_Break(self, node):
        self.add_record("statements", node, statement_type="Break")

    def visit_Continue(self, node):
        self.add_record("statements", node, statement_type="Continue")

    def visit_Pass(self, node):
        self.add_record("statements", node, statement_type="Pass")

    def visit_Delete(self, node):
        self.add_record(
            "statements",
            node,
            statement_type="Delete",
            targets=[self.text(target) for target in node.targets],
        )
        self.generic_visit(node)

    def visit_Expr(self, node):
        self.add_record(
            "statements",
            node,
            statement_type="Expr",
            value=self.text(node.value),
        )
        self.generic_visit(node)

    def visit_BinOp(self, node):
        self.add_record(
            "expressions",
            node,
            expression_type="binary",
            left=self.text(node.left),
            operator=get_node_type(node.op),
            right=self.text(node.right),
        )
        self.generic_visit(node)

    def visit_BoolOp(self, node):
        self.add_record(
            "expressions",
            node,
            expression_type="boolean",
            operator=get_node_type(node.op),
            values=[self.text(value) for value in node.values],
        )
        self.generic_visit(node)

    def visit_Compare(self, node):
        self.add_record(
            "expressions",
            node,
            expression_type="comparison",
            left=self.text(node.left),
            operators=[get_node_type(operator) for operator in node.ops],
            comparators=[self.text(value) for value in node.comparators],
        )
        self.generic_visit(node)

    def visit_IfExp(self, node):
        self.add_record(
            "expressions",
            node,
            expression_type="conditional_expression",
            test=self.text(node.test),
            body=self.text(node.body),
            otherwise=self.text(node.orelse),
        )
        self.generic_visit(node)

    def visit_If(self, node):
        self.extract_control(node, "if", test=self.text(node.test))

    def visit_For(self, node):
        self.extract_control(
            node,
            "for",
            target=self.text(node.target),
            iterable=self.text(node.iter),
        )

    def visit_AsyncFor(self, node):
        self.extract_control(
            node,
            "async_for",
            target=self.text(node.target),
            iterable=self.text(node.iter),
        )

    def visit_While(self, node):
        self.extract_control(node, "while", test=self.text(node.test))

    def visit_With(self, node):
        self.extract_control(
            node,
            "with",
            items=[ast.unparse(item) for item in node.items],
        )

    def visit_AsyncWith(self, node):
        self.extract_control(
            node,
            "async_with",
            items=[ast.unparse(item) for item in node.items],
        )

    def extract_control(self, node, structure_type, **extra):
        self.add_record(
            "control_structures",
            node,
            structure_type=structure_type,
            **extra,
        )
        self.generic_visit(node)

    def visit_ListComp(self, node):
        self.extract_comprehension(node, "list")

    def visit_SetComp(self, node):
        self.extract_comprehension(node, "set")

    def visit_DictComp(self, node):
        self.extract_comprehension(node, "dict")

    def visit_GeneratorExp(self, node):
        self.extract_comprehension(node, "generator")

    def extract_comprehension(self, node, comprehension_type):
        self.add_record(
            "comprehensions",
            node,
            comprehension_type=comprehension_type,
            generators=[ast.unparse(generator) for generator in node.generators],
        )
        self.generic_visit(node)

    def visit_Lambda(self, node):
        self.add_record(
            "lambdas",
            node,
            parameters=get_parameters(node.args, self.source),
            body=self.text(node.body),
        )
        self.generic_visit(node)

    def visit_Assert(self, node):
        self.add_record(
            "assertions",
            node,
            test=self.text(node.test),
            message=self.text(node.msg),
        )
        self.generic_visit(node)

    def visit_Raise(self, node):
        self.add_record(
            "raises",
            node,
            exception=self.text(node.exc),
            cause=self.text(node.cause),
        )
        self.generic_visit(node)

    def visit_Await(self, node):
        self.add_record("awaits", node, value=self.text(node.value))
        self.generic_visit(node)

    def visit_Global(self, node):
        self.add_record(
            "scope_declarations",
            node,
            declaration="global",
            names=list(node.names),
        )
        self.generic_visit(node)

    def visit_Nonlocal(self, node):
        self.add_record(
            "scope_declarations",
            node,
            declaration="nonlocal",
            names=list(node.names),
        )
        self.generic_visit(node)

    def visit_Match(self, node):
        self.add_record(
            "match_statements",
            node,
            subject=self.text(node.subject),
            cases=[self.text(case.pattern) for case in node.cases],
            guards=[self.text(case.guard) for case in node.cases],
        )
        self.generic_visit(node)

    def visit_Try(self, node):
        self.extract_exception_handling(node)

    def visit_TryStar(self, node):
        self.extract_exception_handling(node)

    def extract_exception_handling(self, node):
        self.add_record(
            "exception_handling",
            node,
            handlers=[
                {
                    "exception": self.text(handler.type),
                    "name": handler.name,
                    "handler_source": self.text(handler),
                }
                for handler in node.handlers
            ],
            has_else=bool(node.orelse),
            has_finally=bool(node.finalbody),
        )
        self.generic_visit(node)


def extract_file(file_data, include_verbose=False):
    result = {
        "relative_path": file_data.get("relative_path"),
        "module_name": file_data.get("module_name"),
        "is_package": file_data.get("is_package"),
        "read_successfully": file_data.get("read_successfully", False),
        "extraction_successfully": False,
        "docstring": None,
        "error": None,
        "extracted_data": None,
    }

    if not result["read_successfully"]:
        result["error"] = file_data.get("error", "Source file could not be read.")
        return result

    source = file_data.get("source_code")

    if source is None:
        result["error"] = "Source code is missing."
        return result

    try:
        tree = ast.parse(
            source,
            filename=file_data.get("relative_path", "<unknown>"),
            type_comments=True,
        )
        result["docstring"] = ast.get_docstring(tree)
        visitor = PythonExtractionVisitor(source, include_verbose=include_verbose)
        visitor.visit(tree)
        result["extraction_successfully"] = True
        result["extracted_data"] = visitor.extracted

    except SyntaxError as error:
        result["error"] = {
            "type": "SyntaxError",
            "message": error.msg,
            "line": error.lineno,
            "column": error.offset,
        }

    except Exception as error:
        result["error"] = {
            "type": type(error).__name__,
            "message": str(error),
        }

    return result


def parse_repository(intermediate, include_verbose=False):
    source_files = intermediate.get("source_files", [])
    config_files = intermediate.get("config_files", [])
    parsed_files = [
        extract_file(file_data, include_verbose=include_verbose)
        for file_data in source_files
    ]
    parsed_configs = [
        parse_config_file(config_data)
        for config_data in config_files
    ]

    successful_files = sum(file["extraction_successfully"] for file in parsed_files)
    successful_configs = sum(config["extraction_successfully"] for config in parsed_configs)

    return {
        "parser_version": PARSER_VERSION,
        "repository_metadata": intermediate.get("repository_metadata", {}),
        "file_statistics": {
            "total_files": len(parsed_files),
            "successfully_parsed": successful_files,
            "failed_files": len(parsed_files) - successful_files,
            "total_config_files": len(parsed_configs),
            "configs_parsed": successful_configs,
            "failed_configs": len(parsed_configs) - successful_configs,
        },
        "files": parsed_files,
        "config_files": parsed_configs,
    }


def parse_intermediate_file(
    intermediate_path,
    output_path=None,
    include_verbose=False,
    pretty=False,
):
    input_path = Path(intermediate_path)

    if not input_path.exists():
        raise FileNotFoundError(f"Intermediate file not found: {input_path}")

    with input_path.open("r", encoding="utf-8") as file:
        intermediate = json.load(file)

    parsed_data = parse_repository(intermediate, include_verbose=include_verbose)

    if output_path is None:
        output_path = str(input_path.with_name("repository_parsed.json"))

    output_file = Path(output_path)
    output_file.parent.mkdir(parents=True, exist_ok=True)

    temporary_file = output_file.with_suffix(".tmp")

    with temporary_file.open("w", encoding="utf-8") as file:
        if pretty:
            json.dump(parsed_data, file, indent=2, ensure_ascii=False, default=str)
        else:
            json.dump(parsed_data, file, separators=(",", ":"), ensure_ascii=False, default=str)

    temporary_file.replace(output_file)

    return {
        "parsed_path": str(output_file),
        "file_statistics": parsed_data["file_statistics"],
    }