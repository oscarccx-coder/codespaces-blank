"""Owner-visible plan approval, with an editable exact dispatch scope."""

def review_action(parent, suggestion, original, projects):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
        QLineEdit, QPlainTextEdit, QCheckBox, QPushButton, QMessageBox)
    from dataclasses import replace
    from apollo_action_router import ROUTES, PROJECT_ROUTES, PUBLIC_ROUTES, validate_proposal, conversation_only_reason
    if conversation_only_reason(original):
        return None
    dialog = QDialog(parent)
    dialog.setWindowTitle("Apollo · Review work plan")
    dialog.resize(650, 510)
    layout = QVBoxLayout(dialog)
    title = QLabel("Ready for Apollo to start?")
    title.setStyleSheet("font-size:20px;font-weight:650")
    layout.addWidget(title)
    understood = QLabel(suggestion.understanding)
    understood.setTextFormat(Qt.PlainText)
    understood.setWordWrap(True)
    layout.addWidget(understood)
    origin = QLabel("Interpretation: " + suggestion.source + " · Nothing has started")
    origin.setWordWrap(True)
    layout.addWidget(origin)
    # Exact owner request remains visible separately from a model's proposed goal.
    request = QPlainTextEdit(original)
    request.setReadOnly(True); request.setMaximumHeight(75)
    request.setAccessibleName("Original owner request")
    layout.addWidget(QLabel("Your request")); layout.addWidget(request)
    if suggestion.deductions:
        evidence = QPlainTextEdit("\n".join(suggestion.deductions))
        evidence.setReadOnly(True); evidence.setMaximumHeight(94)
        evidence.setAccessibleName("Conversation evidence and deductions")
        layout.addWidget(QLabel("What Apollo worked out (review, not verified facts)"))
        layout.addWidget(evidence)
    route = QComboBox()
    route.setObjectName("apolloActionRoute")
    for key, entry in ROUTES.items():
        route.addItem(entry[0],key)
    route.setCurrentIndex(max(0,route.findData(suggestion.route)))
    layout.addWidget(QLabel("Send work to")); layout.addWidget(route)
    name = QLineEdit(suggestion.title)
    name.setMaxLength(100)
    name.setAccessibleName("Work title")
    layout.addWidget(name)
    project = QComboBox()
    project.addItem("Create a new Foundry project",None)
    for p in projects:
        project.addItem(f"#{p['id']} · {p['title']} · {p['state']}",p["id"])
    if suggestion.project_id is not None:
        project.setCurrentIndex(max(0,project.findData(suggestion.project_id)))
    layout.addWidget(project)
    goal = QPlainTextEdit(suggestion.goal)
    goal.setAccessibleName("Exact approved work goal")
    goal.setMaximumHeight(115)
    layout.addWidget(QLabel("Editable goal / brief")); layout.addWidget(goal)
    details = QLabel("")
    details.setTextFormat(Qt.PlainText); details.setWordWrap(True)
    layout.addWidget(details)
    consent = QCheckBox("I approve this exact scope and its stated permissions.")
    consent.setObjectName("apolloActionConsent")
    consent.setChecked(False)
    layout.addWidget(consent)
    buttons = QHBoxLayout()
    cancel = QPushButton("Not yet")
    start = QPushButton("Start approved work"); start.setObjectName("primaryAction")
    buttons.addWidget(cancel); buttons.addStretch(); buttons.addWidget(start)
    layout.addLayout(buttons)
    approved = []
    def selected():
        key = route.currentData()
        return replace(suggestion,route=key,goal=goal.toPlainText().strip(),
                       title=name.text().strip(),project_id=project.currentData() if key in PROJECT_ROUTES else None)
    def refresh(*_):
        key = route.currentData()
        project.setVisible(key in PROJECT_ROUTES)
        label, _, stages, scope = ROUTES[key]
        text = "Plan:\n" + " → ".join(stages) + "\n\nPermissions: " + scope
        if key in PUBLIC_ROUTES:
            if key in ("research_report","deep_research_report"):
                from apollo_research_report import queries_for
                text += "\nPublic search queries:\n" + "\n".join(queries_for(goal.toPlainText().strip(),key=="deep_research_report"))
            else:
                text += "\nPublic search starts with this topic: " + goal.toPlainText().strip()[:180]
            text += "\nOnly approve if the topic is public and contains no private information."
        if key == "foundry_assessment" and project.currentData() is None:
            text += "\nSelect an existing project; an assessment cannot create one."
        details.setText(text)
        consent.setChecked(False)  # Any edit invalidates earlier consent.
        start.setEnabled(False)
    def consent_changed(checked):
        try:
            proposal = validate_proposal(selected())
            if conversation_only_reason(proposal.goal):
                raise ValueError("Discussion-only goals cannot start work.")
        except ValueError:
            start.setEnabled(False)
        else:
            start.setEnabled(bool(checked))
    def accept():
        if not consent.isChecked():
            return
        try:
            proposal = validate_proposal(selected())
            if conversation_only_reason(proposal.goal):
                raise ValueError("Discussion-only goals cannot start work.")
            approved.append(proposal)
        except ValueError as exc:
            QMessageBox.warning(dialog,"Review work scope",str(exc))
            return
        dialog.accept()
    route.currentIndexChanged.connect(refresh)
    project.currentIndexChanged.connect(refresh)
    name.textChanged.connect(refresh)
    goal.textChanged.connect(refresh)
    consent.toggled.connect(consent_changed)
    cancel.clicked.connect(dialog.reject)
    start.clicked.connect(accept)
    refresh()
    return approved[0] if dialog.exec() == QDialog.Accepted and approved else None
