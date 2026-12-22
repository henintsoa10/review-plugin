# leave-api

API Laravel 11 de facturation des prestations, multi-entreprise (MySQL 8).

## Règles impératives
- Contrôleurs fins : la logique métier va dans `app/Services`, jamais dans le contrôleur.
- Toute action sur une ressource passe par sa Policy (`$this->authorize(...)`).
- Toute liste ou export utilise le scope `Invoice::forCompany($user)`.
- Entrées validées par `$request->validate()` ou une FormRequest ; jamais `$request->all()` vers un modèle.
- Montants en centimes (entiers) ; affichage via `App\Support\Money::format()`.
- Configuration via `config('services.*')` (fichier `config/services.php`), jamais de valeur en dur.
- Écritures multiples (facture + lignes) dans `DB::transaction()`.

## Fichiers de référence
- Contrôleur : `app/Http/Controllers/InvoiceController.php` — Service : `app/Services/InvoiceService.php`
- Test : `tests/Feature/InvoiceTest.php`
