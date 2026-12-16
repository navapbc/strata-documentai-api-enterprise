class DocumentMetadata:
    # core fields
    FILE_NAME = "fileName"
    ORIGINAL_FILE_NAME = "originalFileName"
    ORIGINAL_FILE_NAME_LOWER = "originalFileNameLower"
    USER_PROVIDED_DOCUMENT_CATEGORY = "userProvidedDocumentCategory"
    PROCESS_STATUS = "processStatus"
    DELETION_TYPE = "deletionType"  # "soft" | "hard" once a record is DELETED
    BDA_INVOCATION_ARN = "bdaInvocationArn"
    BDA_INVOCATION_ID = "bdaInvocationId"
    BDA_PROJECT_ARN_USED = "bdaProjectArn"
    # TODO: Rename to extractionOutputS3Uri - used by both BDA and Textract paths
    BDA_OUTPUT_S3_URI = "bdaOutputS3Uri"
    ERROR_MESSAGE = "errorMessage"
    RESPONSE_CODE = "responseCode"
    PROCESSED_DATE = "processedDate"
    JOB_ID = "jobId"
    SYSTEM_DOCUMENT_ID = "systemDocumentId"
    TRACE_ID = "traceId"
    BATCH_ID = "batchId"
    EXTERNAL_DOCUMENT_ID = "externalDocumentId"
    EXTERNAL_SYSTEM_ID = "externalSystemId"
    AI_CONSENT_FLAG = "aiConsentFlag"
    UPLOAD_METHOD = "uploadMethod"
    UPLOAD_SOURCE = "uploadSource"
    TENANT_ID = "tenantId"
    API_KEY_NAME = "apiKeyName"
    IS_DEMO = "isDemo"
    IS_TEST_RUN = "isTestRun"
    IS_STANDARD_FORM = "isStandardForm"
    V1_API_RESPONSE_JSON = "v1ApiResponseJson"
    CREATED_AT = "createdAt"
    UPDATED_AT = "updatedAt"
    # when the input object was written (what the processor reads)
    S3_INPUT_WRITTEN_AT = "s3InputWrittenAt"
    # when input/output files were purged by S3 lifecycle rules
    S3_INPUT_PURGED_AT = "s3InputPurgedAt"
    S3_OUTPUT_PURGED_AT = "s3OutputPurgedAt"
    # when the original upload landed in preprocessing; the start of total processing time
    S3_PREPROCESSING_WRITTEN_AT = "s3PreprocessingWrittenAt"
    TIME_TO_LIVE = "ttl"

    # preclassification fields
    PRECLASSIFICATION_CATEGORY = "preclassificationCategory"
    PRECLASSIFICATION_CATEGORY_MATCH = "preclassificationCategoryMatch"
    PRECLASSIFICATION_CONFIDENCE = "preclassificationConfidence"
    # legacy: written before tokensByModel; no longer written, kept as read
    # fallbacks for records from older deployments
    PRECLASSIFICATION_INPUT_TOKENS = "preclassificationInputTokens"
    PRECLASSIFICATION_OUTPUT_TOKENS = "preclassificationOutputTokens"
    PRECLASSIFICATION_DURATION_SECONDS = "preclassificationDurationSeconds"
    PRECLASSIFICATION_MODEL_ID = "preclassificationModelId"
    PRECLASSIFICATION_BLUEPRINT_MATCHED_TYPE = "preclassificationBlueprintMatchedType"
    PRECLASSIFICATION_BLUEPRINT_MATCH_CONFIDENCE = "preclassificationBlueprintMatchConfidence"
    # legacy: written before tokensByModel; no longer written, kept as read
    # fallbacks for records from older deployments
    PRECLASSIFICATION_BLUEPRINT_MATCH_INPUT_TOKENS = "preclassificationBlueprintMatchInputTokens"
    PRECLASSIFICATION_BLUEPRINT_MATCH_OUTPUT_TOKENS = "preclassificationBlueprintMatchOutputTokens"
    PRECLASSIFICATION_BLUEPRINT_MATCH_DURATION_SECONDS = (
        "preclassificationBlueprintMatchDurationSeconds"
    )
    PRECLASSIFICATION_BLUEPRINT_MATCH_CATEGORY = "preclassificationBlueprintMatchCategory"
    PRECLASSIFICATION_MAX_DOCUMENT_COUNT_ON_PAGE = "preclassificationMaxDocumentCountOnPage"

    # standard form preclassification match
    PRECLASSIFICATION_MATCHED_STANDARD_FORM_ID = "preclassificationMatchedStandardFormId"
    PRECLASSIFICATION_MISSING_PAGES = "preclassificationMissingPages"

    # image optimization fields
    CROP_BOUNDING_BOX = "cropBoundingBox"
    CROP_RETAINED_PERCENTAGE = "cropRetainedPercentage"
    CROP_DURATION_SECONDS = "cropDurationSeconds"
    # legacy: written before tokensByModel; no longer written, kept as read
    # fallbacks for records from older deployments
    CROP_INPUT_TOKENS = "cropInputTokens"
    CROP_OUTPUT_TOKENS = "cropOutputTokens"
    CROP_MODEL_ID = "cropModelId"
    GRAYSCALE_CONVERSION = "grayscaleConversion"
    PROCESSED_FILE_SIZE_BYTES = "processedFileSizeBytes"

    # performance tracking
    DOCUMENT_PROCESSOR_STARTED_AT = "documentProcessorStartedAt"
    # legacy: written before the extractionStartedAt/CompletedAt/ProcessingTime rename;
    # no longer written, kept as read fallbacks for records from older deployments
    BDA_STARTED_AT = "bdaStartedAt"
    BDA_COMPLETED_AT = "bdaCompletedAt"
    BDA_PROCESSING_TIME_SECONDS = "bdaProcessingTimeSeconds"
    EXTRACTION_STARTED_AT = "extractionStartedAt"
    EXTRACTION_COMPLETED_AT = "extractionCompletedAt"
    EXTRACTION_PROCESSING_TIME_SECONDS = "extractionProcessingTimeSeconds"
    EXTRACTION_WAIT_TIME_SECONDS = "extractionWaitTimeSeconds"
    RESULT_PROCESSOR_STARTED_AT = "resultProcessorStartedAt"
    TOTAL_PROCESSING_TIME_SECONDS = "totalProcessingTimeSeconds"
    IS_DOCUMENT_PROCESSOR_COLD_START = "isDocumentProcessorColdStart"
    PAGES_SENT_TO_BDA = "pagesSentToBda"
    S3_FETCH_DURATION_SECONDS = "s3FetchDurationSeconds"
    BDA_INVOKE_DURATION_SECONDS = "bdaInvokeDurationSeconds"
    BLUR_DETECTION_DURATION_SECONDS = "blurDetectionDurationSeconds"
    IMAGE_OPT_CROP_BLOCK_DURATION_SECONDS = "imageOptCropBlockDurationSeconds"
    IMAGE_OPT_WRITE_DURATION_SECONDS = "imageOptWriteDurationSeconds"

    # file metadata
    FILE_SIZE_BYTES = "fileSizeBytes"
    CONTENT_TYPE = "contentType"
    PAGES_DETECTED = "pagesDetected"
    IS_DOCUMENT_BLURRY = "isDocumentBlurry"
    IS_PASSWORD_PROTECTED = "isPasswordProtected"
    BLUR_ANALYSIS_FAILED = "blurAnalysisFailed"
    OCR_AVG_WORD_CONFIDENCE = "ocrAvgWordConfidence"
    DOCUMENT_WORD_COUNT = "documentWordCount"
    BLUR_LLM_CHECKED = "wasBlurLlmInvoked"
    IS_DOCUMENT_BLURRY_REASON = "isDocumentBlurryReason"
    DOCUMENT_WORD_QUADRANT_STATS = "documentWordQuadrantStats"

    # operational intelligence
    ADDITIONAL_INFO = "additionalInfo"
    RETRY_COUNT = "retryCount"
    FIELD_CONFIDENCE_SCORES = "fieldConfidenceScores"

    # bda processing info
    USED_CATEGORY_SPECIFIC_PROJECT = "usedCategorySpecificProject"
    BDA_REGION_USED = "bdaRegionUsed"
    BDA_MATCHED_BLUEPRINT_NAME = "matchedBlueprintName"
    BDA_MATCHED_BLUEPRINT_CONFIDENCE = "matchedBlueprintConfidence"
    BDA_MATCHED_DOCUMENT_CLASS = "bdaMatchedDocumentClass"

    # list of blueprint fields that were expected but did not have any data extracted
    BDA_MATCHED_BLUEPRINT_FIELD_EMPTY_LIST = "matchedBlueprintFieldEmptyList"
    BDA_MATCHED_BLUEPRINT_FIELD_MISSING_GEOMETRY_LIST = "matchedBlueprintFieldMissingGeometryList"
    BDA_MATCHED_BLUEPRINT_FIELD_BELOW_THRESHOLD_LIST = "matchedBlueprintFieldBelowThresholdList"
    BDA_MATCHED_BLUEPRINT_FIELD_COUNT = "matchedBlueprintFieldCount"
    BDA_MATCHED_BLUEPRINT_FIELD_COUNT_NOT_EMPTY = "matchedBlueprintFieldCountNotEmpty"
    BDA_MATCHED_BLUEPRINT_FIELD_NOT_EMPTY_AVG_CONFIDENCE = (
        "matchedBlueprintFieldNotEmptyAvgConfidence"
    )
    BELOW_EXTRACTION_CONFIDENCE_FLOOR = "belowExtractionConfidenceFloor"
    EXTRACTION_RULES_CONFIGURED = "extractionRulesConfigured"
    MISSING_REQUIRED_FIELD_LIST = "missingRequiredFieldList"
    REQUIRED_FIELD_LIST = "requiredFieldList"
    EXTRACTION_CONFIDENCE_THRESHOLD = "extractionConfidenceThreshold"
    USED_DEFAULT_EXTRACTION_CONFIDENCE_THRESHOLD = "usedDefaultExtractionConfidenceThreshold"

    # extraction method
    EXTRACT_METHOD = "extractionMethod"

    # ocr mapping extraction telemetry

    # compare flag
    IS_COMPARE = "isCompare"

    # per-extraction method fields - stored as maps keyed by method name
    API_RESPONSES_BY_METHOD = "apiResponsesByMethod"
    DURATIONS_BY_METHOD = "durationsByMethod"
    TOKENS_BY_MODEL = "tokensByModel"
    # Per-document cost map in USD, keyed {service_or_model}#{reason}#{sub_reason}#{unit}.
    # Holds LLM costs (unit in/out, same keys as tokensByModel) and per-page BDA/Textract
    # costs (unit pages, e.g. bda#extraction#customOutput#pages), so it can be summed
    # for a document's total.
    ESTIMATED_COST = "estimatedCost"
    # Parallel map to estimatedCost, same key shape, value = integer page count.
    # Only written for service cost entries (BDA/Textract); absent for LLM token keys.
    # Enables rendering "4 pages x $0.05 = $0.20" on cost line items.
    PAGES_BY_SERVICE = "pagesByService"
    # nested fields within durationsByMethod map
    EXTRACTION_DURATION_SECONDS = "extractionDurationSeconds"
    PROCESSING_STARTED_AT = "processingStartedAt"
    PROCESSING_COMPLETED_AT = "processingCompletedAt"
    BDA_INVOCATION_DURATION_SECONDS = "bdaInvocationDurationSeconds"

    # otel trace propagation
    TRACEPARENT = "traceparent"

    # guardduty malware scan
    MALWARE_SCAN_STARTED_AT = "malwareScanStartedAt"
    MALWARE_SCAN_COMPLETED_AT = "malwareScanCompletedAt"
    MALWARE_SCAN_STATUS = "malwareScanStatus"

    # used to determine if a document should be processed or excluded from
    # processing based on the tenant's configuration
    PROCESSING_PERCENTAGE = "processingPercentage"
    PROCESSING_ASSIGNED_VALUE = "processingAssignedValue"
