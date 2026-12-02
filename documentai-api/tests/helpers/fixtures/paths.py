from pathlib import Path

TEST_DOCS_DIR = Path(__file__).parent / "test-documents"
TEST_DOCS_DIR_HAPPY_PATH = TEST_DOCS_DIR / "happy-path"
TEST_DOCS_DIR_REQUIRES_CONVERSION = TEST_DOCS_DIR / "requires-conversion"
SMALL_PDF = TEST_DOCS_DIR_HAPPY_PATH / "synthetic-assets-bank-statement-render.pdf"
SMALL_HEIC = TEST_DOCS_DIR_REQUIRES_CONVERSION / "synthetic-expense-utility-electric-bill-scan.heic"
