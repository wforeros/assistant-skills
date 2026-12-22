# Modelo de datos

Base de datos SQLite, por defecto en `~/.local/share/lector-facturas/expenses.db`.

## Actual

Una sola tabla.

```mermaid
erDiagram
    EXPENSES {
        integer id PK
        text created_at "fecha de subida"
        text status "ready o review"
        text source "photo o text"
        text purchase_date "fecha de la factura"
        text description
        text merchant "establecimiento"
        text tax_id "NIT"
        text address
        text city
        real total
        real tax "impuestos"
        text currency "COP por defecto"
        text payment_method
        text category
        text items "lista en JSON"
        text image_hash UK "detecta fotos repetidas"
        text drive_path "destino en Drive"
        text pending_file "foto sin subir"
    }
```

- La foto no se guarda en la base de datos: solo su huella (`image_hash`) y su destino en Drive.
- `pending_file` tiene valor mientras la foto está esperando subirse.
- `items` se guarda, pero no aparece en `list`, `summary` ni en el CSV.

## Propuesta (no implementada)

```mermaid
erDiagram
    MERCHANTS |o--o{ EXPENSES : "vende"
    CATEGORIES ||--o{ EXPENSES : "clasifica"
    PAYMENT_METHODS |o--o{ EXPENSES : "paga"
    EXPENSES ||--o{ EXPENSE_ITEMS : "contiene"

    MERCHANTS {
        integer id PK
        text name UK
        text tax_id
    }
    CATEGORIES {
        integer id PK
        text name UK
    }
    PAYMENT_METHODS {
        integer id PK
        text name UK
    }
    EXPENSES {
        integer id PK
        integer merchant_id FK
        integer category_id FK
        integer payment_method_id FK
        text purchase_date
        real total
    }
    EXPENSE_ITEMS {
        integer id PK
        integer expense_id FK
        text description
        real amount
    }
```

`EXPENSES` muestra solo las claves y algunas columnas. La dirección y la ciudad seguirían en
`EXPENSES`, porque un mismo establecimiento puede tener varias sedes.

Orden sugerido: `EXPENSE_ITEMS` primero; `MERCHANTS` y `PAYMENT_METHODS` más adelante;
`CATEGORIES` solo si las categorías van a cambiar seguido.
