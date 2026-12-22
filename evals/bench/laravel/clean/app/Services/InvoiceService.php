<?php

namespace App\Services;

use App\Models\Invoice;
use Illuminate\Support\Facades\DB;

class InvoiceService
{
    /** Total d'une facture en centimes, remise « grosse facture » comprise. */
    public function total(Invoice $invoice): int
    {
        $gross = (int) $invoice->lines()->sum('amount_cents');

        if ($gross > config('services.billing.large_invoice_threshold')) {
            $gross -= (int) round($gross * config('services.billing.large_invoice_discount'));
        }

        return $gross;
    }

    /** Renomme les lignes d'une facture brouillon, en une seule transaction. */
    public function renameLines(Invoice $invoice, array $labels): Invoice
    {
        DB::transaction(function () use ($invoice, $labels) {
            foreach ($invoice->lines()->whereIn('id', array_keys($labels))->get() as $line) {
                $line->update(['label' => $labels[$line->id]]);
            }
        });

        return $invoice->load('lines');
    }
}
