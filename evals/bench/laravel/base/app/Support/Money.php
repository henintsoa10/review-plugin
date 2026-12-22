<?php

namespace App\Support;

final class Money
{
    /** Formate un montant en centimes, ex. 123456 → "1 234,56 €". */
    public static function format(int $cents, string $currency = 'EUR'): string
    {
        $formatter = new \NumberFormatter('fr_FR', \NumberFormatter::CURRENCY);

        return $formatter->formatCurrency($cents / 100, $currency);
    }
}
