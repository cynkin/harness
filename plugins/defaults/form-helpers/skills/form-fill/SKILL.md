---
name: form-fill
description: Filling a web form from details the person gave, checking each field, and stopping before submit unless asked.
---

## When to use
The goal gives details to enter into a form on a web page.

## Procedure
1. browser_read the form: list every field with its label, type, and whether it is required.
2. Match each detail to a field by its label, not its position. A detail with no field, or a
   required field with no detail: say so; do not invent a value.
3. Fill in one call where possible (browser_fill_form); use browser_select for drop-downs and
   browser_click for checkboxes and radio buttons; browser_upload for a FILE INPUT.
4. browser_read again and compare each field's value with the detail it should hold.
5. Submit only when the goal says to submit; otherwise stop and report the filled values.

## Never
Type passwords, card numbers or government ids from anywhere but the goal itself; a sign-in uses
browser_sign_in.
