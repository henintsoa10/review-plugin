<?php

namespace Tests\Feature;

use App\Models\Invoice;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

class InvoiceTest extends TestCase
{
    use RefreshDatabase;

    public function test_a_user_cannot_see_an_invoice_of_another_company(): void
    {
        $user = User::factory()->create();
        $invoice = Invoice::factory()->create();

        $this->actingAs($user)->getJson("/api/invoices/{$invoice->id}")->assertForbidden();
    }

    public function test_index_only_lists_invoices_of_the_user_company(): void
    {
        $user = User::factory()->create();
        Invoice::factory()->for($user->company)->create();
        Invoice::factory()->create();

        $this->actingAs($user)->getJson('/api/invoices')->assertJsonCount(1, 'data');
    }
}
