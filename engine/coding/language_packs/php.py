"""
The PHP language pack: composer.json projects (Laravel, Symfony, WordPress plugins...). The note says the package,
the PHP requirement, the framework, PHPUnit / Pest and the static analysis configured; the pack's tools run PHPStan,
PHP CS Fixer (dry run), php -l and composer audit (online, with the user's OK).
"""

from __future__ import annotations

from pathlib import Path

from engine.coding.language_packs import SearchSpec
from engine.coding.language_packs.pack_kit import joined, make_pack, read_json

FRAMEWORKS = (("laravel/framework", "Laravel"), ("symfony/framework-bundle", "Symfony"), ("slim/slim", "Slim"),
              ("cakephp/cakephp", "CakePHP"), ("yiisoft/yii2", "Yii"), ("phpunit/phpunit", "PHPUnit"),
              ("pestphp/pest", "Pest"), ("phpstan/phpstan", "PHPStan"), ("vimeo/psalm", "Psalm"),
              ("friendsofphp/php-cs-fixer", "PHP CS Fixer"), ("doctrine/orm", "Doctrine"))
CONFIGS = ("phpunit.xml", "phpunit.xml.dist", "phpstan.neon", "phpstan.neon.dist", "psalm.xml", ".php-cs-fixer.php",
           ".php-cs-fixer.dist.php")


def facts(root: Path) -> list[str]:
    data = read_json(root / "composer.json")
    requires = {**(data.get("require") or {}), **(data.get("require-dev") or {})}
    parts = [f"package {data.get('name') or root.name}"]
    if requires.get("php"):
        parts.append(f"php {requires['php']}")
    parts.append("composer.lock present" if (root / "composer.lock").exists() else "no composer.lock")
    if (root / "wp-content").is_dir() or any(root.glob("wp-config*.php")):
        parts.append("WordPress")
    found = ["; ".join(parts) + "."]
    used = [label for key, label in FRAMEWORKS if key in requires]
    if used:
        found.append(f"uses: {joined(used)}.")
    configs = [name for name in CONFIGS if (root / name).exists()]
    if configs:
        found.append(f"configs: {joined(configs)}.")
    return found


RULES = (
    "declare(strict_types=1) and typed signatures in new code; prepared statements (PDO / the ORM), never SQL built "
    "from request data; escape the output (XSS); composer require only with the user's OK.",
)

SEARCH = SearchSpec("php", "php", ("php.net", "laravel.com", "symfony.com"), "packagist")

PACK = make_pack("php", "PHP", facts, RULES, search=SEARCH)
