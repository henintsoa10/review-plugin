<?php

namespace App\Services;

use App\Models\Invoice;

class InvoiceService
{
    /** Total d'une facture en centimes, remise « grosse facture » comprise. */
    public function total(Invoice $invoice, bool $withDiscount): int
    {
        $gross = (int) $invoice->lines()->sum('amount_cents');

        if ($withDiscount && $gross > config('services.billing.large_invoice_threshold')) {
            $gross -= (int) round($gross * config('services.billing.large_invoice_discount'));
        }

        return $gross;
    }
}
