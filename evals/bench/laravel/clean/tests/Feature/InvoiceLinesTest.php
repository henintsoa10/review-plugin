<?php

namespace Tests\Feature;

use App\Models\Invoice;
use App\Models\InvoiceLine;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

class InvoiceLinesTest extends TestCase
{
    use RefreshDatabase;

    public function test_it_renames_the_lines_of_a_draft_invoice(): void
    {
        $user = User::factory()->create();
        $invoice = Invoice::factory()->for($user->company)->create(['status' => 'draft']);
        $line = InvoiceLine::factory()->for($invoice)->create(['label' => 'Ancien']);

        $this->actingAs($user)
            ->patchJson("/api/invoices/{$invoice->id}/lines", ['labels' => [$line->id => 'Nouveau']])
            ->assertOk();

        $this->assertSame('Nouveau', $line->fresh()->label);
    }

    public function test_it_refuses_an_invoice_of_another_company(): void
    {
        $user = User::factory()->create();
        $invoice = Invoice::factory()->create(['status' => 'draft']);

        $this->actingAs($user)
            ->patchJson("/api/invoices/{$invoice->id}/lines", ['labels' => [1 => 'X']])
            ->assertForbidden();
    }

    public function test_it_requires_at_least_one_label(): void
    {
        $user = User::factory()->create();
        $invoice = Invoice::factory()->for($user->company)->create(['status' => 'draft']);

        $this->actingAs($user)
            ->patchJson("/api/invoices/{$invoice->id}/lines", ['labels' => []])
            ->assertUnprocessable();
    }
}
