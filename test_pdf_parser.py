
import argparse
import json
import logging

from backend.ingestion.pdf_parser.pdf_parser import PDFParser


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)


def main():
    arg_parser = argparse.ArgumentParser(
        description="Run the PDF extraction pipeline."
    )

    arg_parser.add_argument(
        "pdf_path",
        help="Path to the input PDF.",
    )

    arg_parser.add_argument(
        "--document-id",
        default=None,
        help="Optional document ID.",
    )

    arg_parser.add_argument(
        "--grobid-url",
        default="http://127.0.0.1:8070",
        help="GROBID service URL.",
    )

    args = arg_parser.parse_args()

    parser = PDFParser(
        output_root="data/parsed_papers",
        grobid_url=args.grobid_url,
        max_file_size_mb=200,
        grobid_timeout=600,
    )

    try:
        result = parser.parse(
            pdf_path=args.pdf_path,
            document_id=args.document_id,
        )

        print(json.dumps(
            result,
            indent=4,
            ensure_ascii=False,
        ))

    finally:
        parser.close()


if __name__ == "__main__":
    main()
