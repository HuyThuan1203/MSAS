import SwiftUI
import MSASCore

struct SettingsView: View {
    @EnvironmentObject var model: AppModel
    @State private var token = ""

    var body: some View {
        NavigationStack {
            Form {
                Section(model.t("serverURL")) {
                    TextField("https://msas.example.net", text: $model.serverURLText)
                        .textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.URL)
                    Text("HTTPS required; plain http only for localhost.").font(.footnote).foregroundStyle(.secondary)
                }
                Section(model.t("token")) {
                    SecureField(model.hasToken ? "•••••••• (stored in Keychain)" : "Bearer token", text: $token)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    Button("Save to Keychain") { model.saveToken(token); token = "" }.disabled(token.isEmpty)
                    if model.hasToken { Button("Remove token", role: .destructive) { model.saveToken("") } }
                }
                Section {
                    Button("Connect") { Task { await model.refreshSeries() } }
                    if let m = model.message { Text(m).foregroundStyle(.orange) }
                }
                Section(model.t("language")) {
                    Picker(model.t("language"), selection: $model.language) {
                        Text("English").tag(Language.en)
                        Text("Tiếng Việt").tag(Language.vi)
                    }.pickerStyle(.segmented)
                }
                Section(model.t("layers")) {
                    Toggle("MH / ML", isOn: $model.showMajor)
                    Toggle("S+ / C / B", isOn: $model.showSignals)
                    Toggle("Forming candle", isOn: $model.showPartial)
                }
                Section {
                    Text("Structural display only. No trading advice.").font(.footnote).foregroundStyle(.secondary)
                }
            }
            .navigationTitle(model.t("settings"))
        }
    }
}
