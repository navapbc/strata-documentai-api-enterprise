from __future__ import annotations

from enum import StrEnum


class ResponseCodes(StrEnum):
    SUCCESS = "000"
    # 001 is a legacy code from the prior platform contract and is not used here
    NO_BLUEPRINT_MATCHED = "002"
    AI_CONSENT_DECLINED = "003"
    PROCESSING_EXCLUDED = "004"
    SKIPPED_PER_PRECLASSIFICATION = "005"
    BLUEPRINT_DISABLED = "006"
    MISSING_FIELDS = "101"
    MISCATEGORIZED = "102"
    NO_DOCUMENT_DETECTED = "103"
    BLURRY_DOCUMENT_DETECTED = "104"
    LOW_EXTRACTION_CONFIDENCE = "105"
    PASSWORD_PROTECTED = "106"
    FEWER_PAGES_THAN_EXPECTED = "107"
    MALWARE_DETECTED = "108"
    MULTIPLE_DOCUMENTS_ON_SINGLE_PAGE = "400"
    MULTIPLE_DOCUMENTS_IN_MULTIPAGE = "401"
    INTERNAL_PROCESSING_ERROR = "999"

    @classmethod
    def get_message(cls, code: ResponseCodes) -> str:
        """Get message for response code."""
        messages: dict[str, str] = {
            cls.SUCCESS.value: "Document validation passed",
            cls.PROCESSING_EXCLUDED.value: "Document not chosen for extraction",
            cls.SKIPPED_PER_PRECLASSIFICATION.value: "Skipped per preclassification",
            cls.BLUEPRINT_DISABLED.value: "Tenant disabled blueprint",
            cls.NO_BLUEPRINT_MATCHED.value: "No matching blueprint found",
            cls.AI_CONSENT_DECLINED.value: "Document not processed - AI consent not provided",
            cls.MISSING_FIELDS.value: "Missing fields",
            cls.MISCATEGORIZED.value: "Document category mismatch",
            cls.LOW_EXTRACTION_CONFIDENCE.value: "Average field confidence below tenant threshold",
            cls.PASSWORD_PROTECTED.value: "Password protected document",
            cls.FEWER_PAGES_THAN_EXPECTED.value: "Fewer pages received than expected",
            cls.MALWARE_DETECTED.value: "Malware detected",
            cls.NO_DOCUMENT_DETECTED.value: "No document detected",
            cls.BLURRY_DOCUMENT_DETECTED.value: "Document is blurry",
            cls.MULTIPLE_DOCUMENTS_ON_SINGLE_PAGE.value: "Multiple documents detected on single page",
            cls.MULTIPLE_DOCUMENTS_IN_MULTIPAGE.value: "Pages are not continuations of a single document instance",
            cls.INTERNAL_PROCESSING_ERROR.value: "Internal processing error",
        }
        return messages.get(code, "")

    @classmethod
    def get_evaluation_key(cls, code: ResponseCodes) -> str | None:
        """Map a response code to its evaluation bucket key for the /evaluation endpoint."""
        return {
            cls.BLURRY_DOCUMENT_DETECTED.value: "blur",
            cls.MISSING_FIELDS.value: "missingFields",
            cls.MISCATEGORIZED.value: "miscategorization",
            cls.LOW_EXTRACTION_CONFIDENCE.value: "extractionConfidence",
            cls.PASSWORD_PROTECTED.value: "passwordProtected",
            cls.NO_DOCUMENT_DETECTED.value: "documentDetected",
        }.get(code)

    @classmethod
    def is_document_type_identified(cls, code: ResponseCodes) -> bool:
        """Check if response code indicates the document type was identified (reached validation)."""
        return code in {
            cls.SUCCESS,
            cls.MISSING_FIELDS,
            cls.MISCATEGORIZED,
            cls.LOW_EXTRACTION_CONFIDENCE,
        }

    @classmethod
    def is_success_response_code(cls, code: ResponseCodes) -> bool:
        """Check if response code indicates success (0xx codes)."""
        return code.startswith("0")

    @classmethod
    def get_all(cls) -> list[dict[str, str]]:
        return [{"code": m.value, "message": cls.get_message(m)} for m in cls]

    @classmethod
    def from_str(cls, code: str) -> ResponseCodes | None:
        try:
            return cls(code)
        except ValueError:
            return None
