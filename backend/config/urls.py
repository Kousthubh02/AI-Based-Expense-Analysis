from django.urls import path
from statements.ui_views import dashboard, rule_delete, rule_edit, rule_list
from statements.views import RuleDetailView, RuleListCreateView, StatementUploadView

urlpatterns = [
    path("", dashboard, name="ui-dashboard"),
    path("rules/", rule_list, name="ui-rules"),
    path("rules/<int:pk>/edit/", rule_edit, name="ui-rule-edit"),
    path("rules/<int:pk>/delete/", rule_delete, name="ui-rule-delete"),
    path("api/v1/statement/", StatementUploadView.as_view(), name="statement-upload"),
    path("api/v1/rules/", RuleListCreateView.as_view(), name="rules-list"),
    path("api/v1/rules/<int:pk>/", RuleDetailView.as_view(), name="rules-detail"),
]
