<?php

namespace App\Policies;

use App\Models\Invoice;
use App\Models\User;

class InvoicePolicy
{
    public function view(User $user, Invoice $invoice): bool
    {
        return $invoice->company_id === $user->company_id;
    }

    public function update(User $user, Invoice $invoice): bool
    {
        return $invoice->company_id === $user->company_id && $invoice->status === 'draft';
    }
}
