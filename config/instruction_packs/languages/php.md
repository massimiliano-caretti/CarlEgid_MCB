---
name: lang-php
description: PHP projects (Composer, PHPUnit / Pest, PHPStan, Laravel / Symfony, security)
triggers: composer|phpunit|\bpest\b|phpstan|psalm|php-cs-fixer|laravel|eloquent|artisan|symfony|doctrine|twig|blade|wordpress|\bwp\b|\bpdo\b|\bxss\b|sql injection
---
Procedure for PHP work:
1. Composer: `composer install` from the lock (downloads: user's OK first); `composer require` only with the OK.
2. Verify with programs: lang_check action=build (php -l), action=lint (PHPStan at the project's level),
   action=format_check (PHP CS Fixer dry run); run_tests for PHPUnit / Pest (one test: `--filter name`);
   action=audit runs composer audit (online, asks first).
3. Types: `declare(strict_types=1);`, typed properties, parameters and return types in new code.
4. Security: PDO / the ORM with bound parameters, never SQL from request data; escape output (htmlspecialchars, Blade
   {{ }}, Twig autoescape); CSRF tokens on forms; password_hash / password_verify; validate uploads.
5. Laravel: Eloquent relationships with eager loading (with()), form requests for validation, migrations reviewed
   before `php artisan migrate` (never on a real database without the user's OK). Symfony: services autowired,
   Doctrine migrations reviewed the same way.
6. Asked to search online: solution_search (php.net, the framework docs, Packagist, Stack Overflow, GitHub); verify with the tests.
