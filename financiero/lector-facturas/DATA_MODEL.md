# Modelo de datos

Base de datos SQLite, por defecto en `~/.local/share/lector-facturas/expenses.db`.

## Actual

Dos tablas: cada gasto puede apuntar a un medio de pago.

```mermaid
erDiagram
    PAYMENT_METHODS |o--o{ EXPENSES : "paga"
    PAYMENT_METHODS {
        integer id PK
        text name UK
        text type "credit, debit, cash, wallet, transfer"
        text last4 "ultimos 4 digitos"
        text aliases "lista en JSON"
    }
    EXPENSES {
        integer id PK
        integer payment_method_id FK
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
        text payment_method "como se escribio"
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

## Propuesta (solo `PAYMENT_METHODS` está implementada)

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

Orden sugerido para lo pendiente: `EXPENSE_ITEMS` primero; `MERCHANTS` más adelante;
`CATEGORIES` solo si las categorías van a cambiar seguido.
