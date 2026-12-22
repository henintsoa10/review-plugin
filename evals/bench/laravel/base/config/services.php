<?php

return [
    'pdf' => [
        'url' => env('PDF_SERVICE_URL'),
        'token' => env('PDF_SERVICE_TOKEN'),
    ],
    'billing' => [
        'large_invoice_threshold' => (int) env('LARGE_INVOICE_THRESHOLD', 1000000),
        'large_invoice_discount' => (float) env('LARGE_INVOICE_DISCOUNT', 0.05),
    ],
];
