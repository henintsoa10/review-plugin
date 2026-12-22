<?php

namespace App\Http\Controllers;

use App\Models\Invoice;
use App\Services\InvoiceService;
use App\Support\Money;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;

class ReportController extends Controller
{
    public function __construct(private readonly InvoiceService $invoices)
    {
    }

    public function monthly(Request $request): JsonResponse
    {
        $total = Invoice::forCompany($request->user())
            ->whereMonth('created_at', now()->month)
            ->with('lines')
            ->get()
            ->sum(fn (Invoice $invoice) => $this->invoices->total($invoice));

        return response()->json(['total' => Money::format($total)]);
    }
}
