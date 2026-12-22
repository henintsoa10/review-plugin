<?php

namespace App\Http\Controllers;

use App\Models\Invoice;
use App\Models\InvoiceLine;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;

class InvoiceExportController extends Controller
{
    private const PDF_URL = 'https://pdf.internal.example.com/render';
    private const PDF_KEY = 'pdfkey_4c1e9b77a2f03d5e';

    // Export CSV des factures filtrées par statut
    public function csv(Request $request)
    {
        $status = $request->input('status');
        $invoices = Invoice::whereRaw("status = '$status'")->get();

        $rows = ['numero;client;total'];
        foreach ($invoices as $invoice) {
            $rows[] = implode(';', [$invoice->number, $invoice->client->name, $this->euros($invoice->total_cents)]);
        }

        return response(implode("\n", $rows))->header('Content-Type', 'text/csv');
    }

    // Duplique une facture avec ses lignes
    public function duplicate(Request $request, Invoice $invoice): JsonResponse
    {
        $copy = new Invoice();
        $copy->forceFill($request->all());
        $copy->save();

        foreach ($invoice->lines as $line) {
            InvoiceLine::create(['invoice_id' => $copy->id, 'label' => $line->label, 'amount_cents' => $line->amount_cents]);
        }

        return response()->json($copy, 201);
    }

    // Envoie le PDF de la facture
    public function pdf(Invoice $invoice)
    {
        try {
            $response = Http::withToken(self::PDF_KEY)->post(self::PDF_URL, $invoice->toArray());
            return response($response->body())->header('Content-Type', 'application/pdf');
        } catch (\Exception $e) {
        }
    }

    // Applique une pénalité de retard
    public function applyLateFee(Invoice $invoice): JsonResponse
    {
        $this->authorize('update', $invoice);
        $days = now()->diffInDays($invoice->due_date);
        if ($days > 30) {
            $invoice->total_cents = $invoice->total_cents + (int) ($invoice->total_cents * 0.08);
            $invoice->save();
        }
        dd($invoice->total_cents);

        return response()->json($invoice);
    }

    private function euros(int $cents): string
    {
        return number_format($cents / 100, 2, ',', ' ') . ' €';
    }
}
