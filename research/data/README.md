# Блок «Дані» (Стас)

* `data_block.ipynb` — увесь блок даних з виходами: зріз і оновлення до листопада 2026, чиста таблиця, реальний приріст через CPI GUS (перерахунок вручну), воронка вибірки 4004 → 2002, описова статистика (середнє, медіана, SD, асиметрія, ексцес), Шапіро–Вілк і QQ-plot за групами, графіки (гістограми, boxplot за темами, scatter, медіана за роками), survivorship bias.
* `lego_sets_clean.csv` — чиста таблиця: 2002 набори × 18 колонок, один рядок = один набір. Створюється першими комірками ноутбука; словник колонок — у розділі 2.

Перевірка коду H2 — `research/h2/h2_code_review.ipynb`: незалежне відтворення всіх головних чисел H2 через scikit-learn і scipy.

Запуск з кореня репозиторію:

```bash
jupyter nbconvert --to notebook --execute --inplace research/data/data_block.ipynb
jupyter nbconvert --to notebook --execute --inplace research/h2/h2_code_review.ipynb
```
