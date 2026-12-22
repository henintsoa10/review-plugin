<?php

namespace App\Http\Controllers;

use App\Models\Invoice;
use App\Services\InvoiceService;
use App\Support\Money;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;

class InvoiceController extends Controller
{
    public function __construct(private readonly InvoiceService $invoices)
    {
    }

    public function index(Request $request): JsonResponse
    {
        $invoices = Invoice::forCompany($request->user())->with('client')->latest()->paginate(50);

        return response()->json($invoices);
    }

    public function show(Invoice $invoice): JsonResponse
    {
        $this->authorize('view', $invoice);

        return response()->json([
            'invoice' => $invoice->load('client', 'lines'),
            'total' => Money::format($this->invoices->total($invoice)),
        ]);
    }

    public function renameLines(Request $request, Invoice $invoice): JsonResponse
    {
        $this->authorize('update', $invoice);

        $validated = $request->validate([
            'labels' => ['required', 'array', 'min:1'],
            'labels.*' => ['required', 'string', 'max:255'],
        ]);

        return response()->json($this->invoices->renameLines($invoice, $validated['labels']));
    }
}
