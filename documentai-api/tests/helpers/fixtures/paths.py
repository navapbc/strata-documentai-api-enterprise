from pathlib import Path

TEST_DOCS_DIR = Path(__file__).parent / "test-documents"
TEST_DOCS_DIR_HAPPY_PATH = TEST_DOCS_DIR / "happy-path"
TEST_DOCS_DIR_REQUIRES_CONVERSION = TEST_DOCS_DIR / "requires-conversion"
SMALL_PDF = TEST_DOCS_DIR_HAPPY_PATH / "synthetic-assets-bank-statement-render.pdf"
SMALL_HEIC = TEST_DOCS_DIR_REQUIRES_CONVERSION / "synthetic-expense-utility-electric-bill-scan.heic"

_STANDARD_FORMS_DIR = TEST_DOCS_DIR / "standard-forms"

WH_380_E_6_2020_FULL_FILLABLE = (
    _STANDARD_FORMS_DIR / "wh-380-e/6-2020/wh-380-e-6-2020-full-fillable.pdf"
)
WH_380_E_6_2020_FULL_FLAT = _STANDARD_FORMS_DIR / "wh-380-e/6-2020/wh-380-e-6-2020-full-flat.pdf"
WH_380_E_6_2020_SPARSE_FILLABLE = (
    _STANDARD_FORMS_DIR / "wh-380-e/6-2020/wh-380-e-6-2020-sparse-fillable.pdf"
)
WH_380_E_6_2020_FIRST_OPTIONS_FILLABLE = (
    _STANDARD_FORMS_DIR / "wh-380-e/6-2020/wh-380-e-6-2020-first-options-fillable.pdf"
)
WH_380_E_6_2020_LAST_OPTIONS_FILLABLE = (
    _STANDARD_FORMS_DIR / "wh-380-e/6-2020/wh-380-e-6-2020-last-options-fillable.pdf"
)

WH_380_F_6_2020_FULL_FILLABLE = (
    _STANDARD_FORMS_DIR / "wh-380-f/6-2020/wh-380-f-6-2020-full-fillable.pdf"
)
WH_380_F_6_2020_FULL_FLAT = _STANDARD_FORMS_DIR / "wh-380-f/6-2020/wh-380-f-6-2020-full-flat.pdf"
WH_380_F_6_2020_SPARSE_FILLABLE = (
    _STANDARD_FORMS_DIR / "wh-380-f/6-2020/wh-380-f-6-2020-sparse-fillable.pdf"
)
WH_380_F_6_2020_FIRST_OPTIONS_FILLABLE = (
    _STANDARD_FORMS_DIR / "wh-380-f/6-2020/wh-380-f-6-2020-first-options-fillable.pdf"
)
WH_380_F_6_2020_LAST_OPTIONS_FILLABLE = (
    _STANDARD_FORMS_DIR / "wh-380-f/6-2020/wh-380-f-6-2020-last-options-fillable.pdf"
)

# the full-flat F rendered to images: no text layer, so text-match cannot read it without OCR
WH_380_F_6_2020_FULL_FLAT_IMAGE_ONLY = (
    _STANDARD_FORMS_DIR / "wh-380-f/6-2020/wh-380-f-6-2020-full-flat-image-only.pdf"
)
WH_380_F_6_2020_FULL_FLAT_IMAGE_ONLY_PAGE1 = (
    _STANDARD_FORMS_DIR / "wh-380-f/6-2020/wh-380-f-6-2020-full-flat-image-only-page1.png"
)
