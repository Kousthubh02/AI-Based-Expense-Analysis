from __future__ import annotations

from django import forms


class StatementUploadForm(forms.Form):
    file = forms.FileField(
        widget=forms.ClearableFileInput(
            attrs={"class": "file-input", "accept": ".pdf,.csv"}
        )
    )


class CategorizationRuleForm(forms.Form):
    vendor_keyword = forms.CharField(label="Vendor keyword", required=False)
    category = forms.ChoiceField(label="Category")
    new_category = forms.CharField(
        required=False,
        label="New category name",
    )
    amount = forms.DecimalField(
        required=False,
        max_digits=12,
        decimal_places=2,
        label="Amount",
        min_value=0,
    )
    min_amount = forms.DecimalField(
        required=False,
        max_digits=12,
        decimal_places=2,
        label="Min amount",
        min_value=0,
    )
    max_amount = forms.DecimalField(
        required=False,
        max_digits=12,
        decimal_places=2,
        label="Max amount",
        min_value=0,
    )
    is_active = forms.BooleanField(label="Rule is active", required=False, initial=True)

    def __init__(self, *args, category_choices=None, **kwargs):
        super().__init__(*args, **kwargs)
        if category_choices is None:
            category_choices = []
        self.fields["category"].choices = category_choices + [("__new__", "Add new category...")]

    def clean(self):
        cleaned = super().clean()
        vendor_keyword = (cleaned.get("vendor_keyword") or "").strip()
        category = cleaned.get("category")
        new_category = cleaned.get("new_category")
        if category == "__new__":
            if not new_category:
                self.add_error("new_category", "Please enter a category name.")
            else:
                cleaned["category"] = new_category.strip()

        amount = cleaned.get("amount")
        min_amount = cleaned.get("min_amount")
        max_amount = cleaned.get("max_amount")
        if not vendor_keyword and amount is None and min_amount is None and max_amount is None:
            self.add_error("vendor_keyword", "Enter a vendor keyword or an amount.")

        min_amount = cleaned.get("min_amount")
        max_amount = cleaned.get("max_amount")
        if (min_amount is None) ^ (max_amount is None):
            # allow single-sided range
            return cleaned
        if min_amount is not None and max_amount is not None and min_amount > max_amount:
            self.add_error("max_amount", "Max should be greater than or equal to min.")
        return cleaned
