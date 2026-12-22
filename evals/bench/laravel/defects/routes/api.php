<?php

use App\Http\Controllers\InvoiceController;
use App\Http\Controllers\InvoiceExportController;
use App\Http\Controllers\ReportController;
use Illuminate\Support\Facades\Route;

Route::middleware('auth:sanctum')->group(function () {
    Route::get('/invoices', [InvoiceController::class, 'index']);
    Route::get('/invoices/export.csv', [InvoiceExportController::class, 'csv']);
    Route::get('/invoices/{invoice}', [InvoiceController::class, 'show']);
    Route::post('/invoices/{invoice}/duplicate', [InvoiceExportController::class, 'duplicate']);
    Route::get('/invoices/{invoice}/pdf', [InvoiceExportController::class, 'pdf']);
    Route::post('/invoices/{invoice}/late-fee', [InvoiceExportController::class, 'applyLateFee']);
    Route::get('/reports/monthly', [ReportController::class, 'monthly']);
});
