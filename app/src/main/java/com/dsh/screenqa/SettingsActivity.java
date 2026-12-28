package com.dsh.screenqa;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.provider.Settings;
import android.text.InputType;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.EditorInfo;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.io.InputStream;
import java.lang.ref.WeakReference;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Executor;
import java.util.concurrent.Executors;

public class SettingsActivity extends Activity {

    private static final int REQ_KB = 200;
    static final Executor FILES = Executors.newSingleThreadExecutor(
            task -> new Thread(task, "screenqa-import"));
    private volatile int statusVersion;

    private EditText keyInput;
    private TextView keyHint;
    private Button captureButton;
    private Button saveButton;
    private Button testButton;
    private boolean formReady;
    private boolean credentialFailed;
    private boolean keySaved;
    private EditText modelInput;
    private EditText reasonerInput;
    private EditText visionInput;
    private CheckBox allowVision;
    private CheckBox allowLegacyTrigger;
    private EditText baseInput;
    private TextView statusView;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        buildUi();
        load();
    }

    private void buildUi() {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(0xFF101014);
        scroll.setFillViewport(true);
        scroll.setFitsSystemWindows(true);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(22), dp(28), dp(22), dp(32));
        scroll.addView(root, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        setContentView(scroll);

        TextView title = new TextView(this);
        title.setText(R.string.app_name);
        title.setTextColor(Color.WHITE);
        title.setTextSize(26);
        title.setTypeface(null, Typeface.BOLD);
        root.addView(title);

        TextView subtitle = new TextView(this);
        subtitle.setText("使用快捷开关或下方按钮识题。题库命中时直接显示答案，未命中时会向配置的接口发送题目文字和相关资料。");
        subtitle.setTextColor(0xFFB8B8C0);
        subtitle.setTextSize(14);
        subtitle.setLineSpacing(dp(3), 1f);
        root.addView(subtitle, topMargin(dp(8)));

        captureButton = button("返回上一页并识别（使用已保存的设置）");
        captureButton.setOnClickListener(v -> {
            if (!Settings.canDrawOverlays(this)) {
                Toast.makeText(this, "请先授予 ScreenQA 悬浮窗权限", Toast.LENGTH_LONG).show();
                return;
            }
            if (!ScreenCaptureService.isConnected()) {
                Toast.makeText(this, R.string.accessibility_disconnected, Toast.LENGTH_LONG).show();
                refreshStatus();
                return;
            }
            finish();
            CapturePipeline.start(getApplicationContext());
        });
        root.addView(captureButton, topMargin(dp(12)));

        addLabel(root, "DeepSeek API Key");
        keyInput = new EditText(this);
        keyInput.setHint("sk-...");
        keyInput.setSingleLine(true);
        keyInput.setTextSize(14);
        keyInput.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        keyInput.setSaveEnabled(false);
        keyInput.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        keyInput.setImeOptions(EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        styleInput(keyInput);
        root.addView(keyInput, topMargin(dp(6)));
        keyHint = new TextView(this);
        keyHint.setTextColor(0xFFB8B8C0);
        keyHint.setTextSize(13);
        root.addView(keyHint, topMargin(dp(6)));

        addLabel(root, "选择题模型");
        modelInput = new EditText(this);
        modelInput.setHint("deepseek-chat");
        modelInput.setSingleLine(true);
        modelInput.setTextSize(14);
        styleInput(modelInput);
        root.addView(modelInput, topMargin(dp(6)));

        addLabel(root, "填空/简答模型（深度思考）");
        reasonerInput = new EditText(this);
        reasonerInput.setHint("deepseek-reasoner");
        reasonerInput.setSingleLine(true);
        reasonerInput.setTextSize(14);
        styleInput(reasonerInput);
        root.addView(reasonerInput, topMargin(dp(6)));

        addLabel(root, "视觉模型（可选）");
        visionInput = new EditText(this);
        visionInput.setHint("deepseek-flash");
        visionInput.setSingleLine(true);
        visionInput.setTextSize(14);
        styleInput(visionInput);
        root.addView(visionInput, topMargin(dp(6)));

        allowVision = checkBox("允许向配置的接口发送裁剪后的屏幕截图，用于图形题或 OCR 失败时的视觉识别。图片可能含无关信息。");
        root.addView(allowVision, topMargin(dp(8)));

        addLabel(root, "API 地址");
        baseInput = new EditText(this);
        baseInput.setHint("https://api.deepseek.com");
        baseInput.setSingleLine(true);
        baseInput.setTextSize(14);
        styleInput(baseInput);
        root.addView(baseInput, topMargin(dp(6)));

        allowLegacyTrigger = checkBox("允许同签名且已获授权的应用在未提供身份时触发识题。Android 11–13 使用新版配套 TapTap 时需要开启。");
        root.addView(allowLegacyTrigger, topMargin(dp(8)));

        saveButton = button("保存");
        saveButton.setOnClickListener(v -> save());
        root.addView(saveButton, topMargin(dp(18)));

        testButton = button("测试 DeepSeek 连接");
        testButton.setOnClickListener(v -> testConnection());
        root.addView(testButton, topMargin(dp(8)));

        Button knowledge = button("导入知识库 .txt");
        knowledge.setOnClickListener(v -> pickKnowledgeFiles());
        root.addView(knowledge, topMargin(dp(8)));

        statusView = new TextView(this);
        statusView.setTextColor(0xFFB8B8C0);
        statusView.setTextSize(13);
        statusView.setLineSpacing(dp(3), 1f);
        root.addView(statusView, topMargin(dp(18)));

        addDivider(root);

        Button overlay = button("授予悬浮窗权限");
        overlay.setOnClickListener(v -> openOverlaySettings());
        root.addView(overlay, topMargin(dp(8)));

        Button accessibility = button("打开无障碍设置（启用静默截屏）");
        accessibility.setOnClickListener(v -> openAccessibilitySettings());
        root.addView(accessibility, topMargin(dp(8)));

        Button taptap = button("打开 TapTap 设置");
        taptap.setOnClickListener(v -> openTapTap());
        root.addView(taptap, topMargin(dp(8)));

        Button closeOverlay = button("关闭当前悬浮窗");
        closeOverlay.setOnClickListener(v -> {
            OverlayManager.removeAll();
            Toast.makeText(this, "已关闭悬浮窗", Toast.LENGTH_SHORT).show();
        });
        root.addView(closeOverlay, topMargin(dp(8)));

        TextView tip = new TextView(this);
        tip.setText(R.string.setup_help);
        tip.setTextColor(0xFF8F8F98);
        tip.setTextSize(12);
        tip.setLineSpacing(dp(3), 1f);
        root.addView(tip, topMargin(dp(20)));
    }

    private void setFormReady(boolean ready) {
        formReady = ready;
        for (View view : new View[]{keyInput, modelInput, reasonerInput, visionInput, baseInput,
                allowVision, allowLegacyTrigger, saveButton, testButton, captureButton}) {
            view.setEnabled(ready);
        }
    }

    private void showKeyStatus() {
        boolean restart = Prefs.vault(this).needsRestart();
        keyHint.setTextColor(credentialFailed || restart ? 0xFFFFB4AB : 0xFFB8B8C0);
        keyHint.setText(restart ? "无法确认设置是否写入。联网已停用，请重启并核对配置。"
                : credentialFailed ? "密钥读取或迁移失败，已停用联网。请检查设备和 API 地址，或重新输入密钥。"
                : "密钥由此设备的 Android Keystore 保护。清空后保存将改为仅使用本地题库。");
    }

    private void load() {
        setFormReady(false);
        keyHint.setText("正在检查本地密钥…");
        Context app = getApplicationContext();
        WeakReference<SettingsActivity> owner = new WeakReference<>(this);
        FILES.execute(() -> {
            Prefs.Access saved = Prefs.access(app);
            app.getMainExecutor().execute(() -> {
                SettingsActivity activity = owner.get();
                if (activity != null && !activity.isFinishing() && !activity.isDestroyed()) {
                    activity.displaySettings(saved);
                }
            });
        });
    }

    private void displaySettings(Prefs.Access saved) {
        keyInput.setText(saved.key);
        keySaved = !saved.key.isEmpty();
        credentialFailed = saved.failed;
        modelInput.setText(Prefs.model(this));
        reasonerInput.setText(Prefs.reasonerModel(this));
        visionInput.setText(Prefs.visionModel(this));
        allowVision.setChecked(Prefs.allowVision(this));
        allowLegacyTrigger.setChecked(Prefs.allowLegacyTrigger(this));
        baseInput.setText(saved.endpoint);
        showKeyStatus();
        setFormReady(!Prefs.vault(this).needsRestart());
        refreshStatus();
    }

    private void save() {
        if (!formReady) return;
        String key = keyInput.getText().toString().trim();
        String endpoint = baseInput.getText().toString().trim();
        if (credentialFailed && key.isEmpty()) {
            Toast.makeText(this, "密钥不可读，原配置已保留。请重新输入密钥。", Toast.LENGTH_LONG).show();
            return;
        }
        if (!key.isEmpty() && !DeepSeekClient.validEndpoint(endpoint)) {
            Toast.makeText(this, "请填写有效的 HTTPS 接口地址", Toast.LENGTH_LONG).show();
            return;
        }
        OverlayManager.removeAll();
        statusVersion++;
        setFormReady(false);
        keyHint.setText("正在保存并核对设置…");
        String model = modelInput.getText().toString();
        String reasoner = reasonerInput.getText().toString();
        String vision = visionInput.getText().toString();
        boolean sendImages = allowVision.isChecked();
        boolean legacy = allowLegacyTrigger.isChecked();
        Context app = getApplicationContext();
        WeakReference<SettingsActivity> owner = new WeakReference<>(this);
        FILES.execute(() -> {
            boolean success = Prefs.save(app, key, model, endpoint, reasoner, vision, sendImages, legacy);
            boolean online = !key.isEmpty();
            app.getMainExecutor().execute(() -> {
                SettingsActivity activity = owner.get();
                if (activity != null && !activity.isDestroyed() && !activity.isFinishing()) {
                    activity.afterSave(success, online);
                }
            });
        });
    }

    private void afterSave(boolean success, boolean online) {
        boolean restart = Prefs.vault(this).needsRestart();
        if (success) {
            keySaved = online;
            credentialFailed = false;
        } else if (restart) {
            keySaved = false;
            credentialFailed = true;
        }
        showKeyStatus();
        setFormReady(!restart);
        String notice = success ? (online ? "已加密保存" : "已保存，仅使用本地题库")
                : restart ? "保存状态未知，请重启并核对设置" : "保存失败，原设置已保留。请检查密钥库和存储空间。";
        Toast.makeText(this, notice, Toast.LENGTH_LONG).show();
        refreshStatus();
    }

    private void testConnection() {
        if (!formReady) return;
        String key = keyInput.getText().toString().trim();
        if (key.isEmpty()) {
            Toast.makeText(this, "请先填入 API Key", Toast.LENGTH_SHORT).show();
            return;
        }
        int version = ++statusVersion;
        statusView.setText(R.string.connection_testing);
        DeepSeekClient.ask(key,
                baseInput.getText().toString(),
                modelInput.getText().toString().trim().isEmpty() ? "deepseek-chat" : modelInput.getText().toString().trim(),
                "请回答：1+1 等于几？只回答数字。",
                false, 1024,
                new DeepSeekClient.Callback() {
                    @Override
                    public boolean isActive() {
                        return version == statusVersion;
                    }

                    @Override
                    public void onSuccess(String answer) {
                        statusView.setText(getString(R.string.connection_success, answer));
                    }

                    @Override
                    public void onError(String message) {
                        statusView.setText(getString(R.string.connection_failed, message));
                    }
                });
    }

    private void openOverlaySettings() {
        try {
            Intent intent = new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                    Uri.parse("package:" + getPackageName()));
            startActivity(intent);
        } catch (Exception e) {
            Toast.makeText(this, "无法打开悬浮窗设置：" + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    private void openAccessibilitySettings() {
        try {
            startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS));
        } catch (Exception e) {
            Toast.makeText(this, "无法打开无障碍设置：" + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    private void openTapTap() {
        Intent intent = new Intent();
        intent.setClassName("com.kieronquinn.app.taptap",
                "com.kieronquinn.app.taptap.ui.activities.MainActivity");
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            startActivity(intent);
        } catch (Exception e) {
            Toast.makeText(this, "没有找到 TapTap", Toast.LENGTH_SHORT).show();
        }
    }

    private void refreshStatus() {
        if (statusView == null) {
            return;
        }
        int version = ++statusVersion;
        displayStatus("读取中…");
        Context app = getApplicationContext();
        WeakReference<SettingsActivity> owner = new WeakReference<>(this);
        FILES.execute(() -> {
            String status = knowledgeStatus(app);
            app.getMainExecutor().execute(() -> {
                SettingsActivity activity = owner.get();
                if (activity != null && version == activity.statusVersion && !activity.isFinishing()) {
                    activity.displayStatus(status);
                }
            });
        });
    }

    private static String knowledgeStatus(Context app) {
        try {
            return LocalKnowledge.status(app);
        } catch (RuntimeException e) {
            return "存储不可用";
        }
    }

    private void displayStatus(String knowledge) {
        boolean key = keySaved;
        boolean overlay = Settings.canDrawOverlays(this);
        boolean accessibility = ScreenCaptureService.isConnected();
        statusView.setText(getString(R.string.status_summary, key ? "✅" : "❌",
                overlay ? "✅" : "❌", accessibility ? "✅" : "❌", knowledge));
        if (!accessibility) statusView.append("\n" + getString(R.string.accessibility_disconnected));
    }

    private void pickKnowledgeFiles() {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("text/plain");
        intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        startActivityForResult(intent, REQ_KB);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQ_KB || resultCode != RESULT_OK || data == null) {
            return;
        }
        List<Uri> uris = new ArrayList<>();
        if (data.getClipData() != null) {
            for (int i = 0; i < data.getClipData().getItemCount(); i++) {
                uris.add(data.getClipData().getItemAt(i).getUri());
            }
        } else if (data.getData() != null) {
            uris.add(data.getData());
        }
        Context app = getApplicationContext();
        WeakReference<SettingsActivity> owner = new WeakReference<>(this);
        FILES.execute(() -> {
            String message = importFiles(app, uris);
            app.getMainExecutor().execute(() -> {
                SettingsActivity activity = owner.get();
                if (activity == null || activity.isDestroyed() || activity.isFinishing()) {
                    return;
                }
                Toast.makeText(activity, message, Toast.LENGTH_LONG).show();
                activity.refreshStatus();
            });
        });
    }

    private static String importFiles(Context app, List<Uri> uris) {
        int copied = 0;
        for (Uri uri : uris) {
            if (uri == null || !"content".equals(uri.getScheme())) {
                continue;
            }
            try (InputStream in = app.getContentResolver().openInputStream(uri)) {
                LocalKnowledge.importText(app, in);
                copied++;
            } catch (Exception ignored) {
                // Summarize skipped files without echoing provider errors.
            }
        }
        try {
            LocalKnowledge.refresh(app);
        } catch (RuntimeException e) {
            return "已导入 " + copied + " 个文件，题库暂时无法刷新。";
        }
        String summary = "已导入 " + copied + " 个文件";
        if (copied < uris.size()) {
            summary += "，跳过 " + (uris.size() - copied) + " 个。请检查文件是否可读且不超过 2 MB。";
        }
        return summary;
    }

    private CheckBox checkBox(String label) {
        CheckBox box = new CheckBox(this);
        box.setText(label);
        box.setTextColor(0xFFB8B8C0);
        box.setTextSize(14);
        return box;
    }

    @Override
    protected void onResume() {
        super.onResume();
        refreshStatus();
    }

    @Override
    protected void onDestroy() {
        statusVersion++;
        if (keyInput != null) keyInput.setText("");
        super.onDestroy();
    }

    private void addLabel(LinearLayout root, String text) {
        TextView label = new TextView(this);
        label.setText(text);
        label.setTextColor(0xFFE6E6EA);
        label.setTextSize(13);
        label.setTypeface(null, Typeface.BOLD);
        root.addView(label, topMargin(dp(16)));
    }

    private void addDivider(LinearLayout root) {
        android.view.View divider = new android.view.View(this);
        divider.setBackgroundColor(0xFF2A2A33);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(1));
        lp.topMargin = dp(20);
        root.addView(divider, lp);
    }

    private Button button(String text) {
        Button button = new Button(this);
        button.setText(text);
        button.setAllCaps(false);
        button.setTextColor(Color.WHITE);
        button.setTextSize(14);
        GradientDrawable background = new GradientDrawable();
        background.setColor(0xFF2A2A33);
        background.setCornerRadius(dp(10));
        button.setBackground(background);
        return button;
    }

    private void styleInput(EditText input) {
        GradientDrawable background = new GradientDrawable();
        background.setColor(0xFF1C1C22);
        background.setCornerRadius(dp(10));
        background.setStroke(dp(1), 0xFF33333A);
        input.setBackground(background);
        input.setTextColor(Color.WHITE);
        input.setHintTextColor(0xFF777780);
        input.setPadding(dp(12), dp(10), dp(12), dp(10));
    }

    private LinearLayout.LayoutParams topMargin(int px) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = px;
        return lp;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
