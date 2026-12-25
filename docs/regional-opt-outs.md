# Opt out in mainland China, Hong Kong, Macao or Taiwan

Choose a company that already has your details. Start with a message it sent, a listing about you, or an app's published list of third-party services. If the app names a tracking provider, check that provider's own controls below. A privacy request can reveal a new connection between your name and an address or number. Avoid sending it to a list of unfamiliar companies.

**Select the law and the language separately.** A Chinese-language website or a Chinese parent company alone does not settle which law applies. Use `general` for a request based on the recipient's privacy policy if you are unsure. These are drafts for personal use. The project has not had them certified by a local lawyer or independent translator.

## 简体中文

先核实收件方。运行 `python fuck_data_brokers.py optout cn` 可获取拒绝营销的文字。加上 `--kind removal` 可一并申请删除符合条件的个人信息。若企业页面显示了您的电话或邮箱，请用 `--kind listing`。若想退出应用内的设备画像，请用 `--kind device` 了解办理渠道。无法确定适用法律时，请用 `optout general --lang zh-Hans`。第一行是主题。请替换方括号内的内容，只提供对方已有且核对所必需的信息。工具不会代发，请勿通过普通邮件发送身份证照片、设备标识符或短信验证码。

## 繁體中文

請先確認對方確實持有您的資料，並核實其官方聯絡方式。執行 `python fuck_data_brokers.py optout hk` 可取得香港版本。澳門請用 `mo`，臺灣請用 `tw`。預設要求停止行銷或直接促銷。加上 `--kind removal` 可一併要求在適用情況下移除資料。適用法律不明時，請用 `optout general --lang zh-Hant`。首行是主旨。請替換方括號內的內容，只填寫對方已有且核對所需的資料。工具不會代為寄送。請勿以一般電子郵件傳送身分證件影本、裝置識別碼或驗證碼。

## Português

Para Macau, execute `python fuck_data_brokers.py optout mo --lang pt`. Por defeito, o texto pede que cesse o marketing directo. Acrescente `--kind removal` para pedir também o apagamento, quando aplicável. Em caso de dúvida sobre a lei aplicável, use `optout general --lang pt`. A primeira linha é o assunto. Substitua o texto entre parênteses rectos pelo mínimo de dados que a entidade já conheça. Confirme o canal oficial antes de enviar. O programa não envia o pedido. Evite enviar documentos de identificação, identificadores de dispositivos ou códigos de verificação por correio electrónico.

## Make all eligible requests in one go

[Download the main branch](https://github.com/gary23w/f-ck_data_brokers/archive/refs/heads/main.zip) and extract it. From the folder containing `fuck_data_brokers.py`, run the following command or choose **A** on the first menu page.

```
python fuck_data_brokers.py optout-all
```

1. Check the list for where you live. The tool uses your saved profile or asks for your location. Add `--preview` to check without saving. A company in your region might learn your name and email for the first time. To leave one out, run `skip NAME` after setup.
2. Choose **S** to send the listed first emails and prepare forms, **D** to save drafts and forms, or press **Enter** to cancel. If you have no profile yet, enter your name and email. Only sending needs a connected mailbox or its settings.
3. For a new HKJunkCall request enter your own +852 number, or for Whoscall your own +886 number. Press Enter to omit just that provider. Keep verification codes to yourself.
4. Open **forms.html**. Review the instructions and submit forms yourself. Only then mark each submitted form with `sent REF`. Choose browser or phone steps separately. Opening a browser control can change its cookies.

This is a one-time choice. Existing drafts are reused and skipped providers stay out. Only first requests in this review can go out. Your queued replies, reminders and `business` setting stay separate. A scheduled sender leaves these first drafts alone. After interruption, run `optout-all` again for the rest.

With an assistant, use `fdb_optout_all` to preview the same list. Review it with the person and get their approval before passing the review code as `approved` with `action` set to `draft` or `send`. The assistant needs `FDB_SMTP_PASS` to send. Use the command line for OAuth.

## Check sources or choose one provider

Select your place of residence in `setup`. It accepts Mainland China (`china`), Hong Kong (`hong_kong`), Macao (`macao`, also Macau) and Taiwan (`taiwan`). Use the corresponding location instead of a saved “Anywhere else” profile. If you have moved, review your old downloads and discard outdated copies yourself.

```
python fuck_data_brokers.py setup
python fuck_data_brokers.py find
```

In these four locations, `find` shows the coverage source, review date and official removal page. A general entry in a US registry, an unknown address, a manual addition or a match by name alone cannot qualify a broker. Nor can a redirect in a reply change the reviewed destination. An empty list means there is no matching reviewed route. Old receipts stay in the history.

Choose only a provider you recognise. Work-contact requests start off. For **Lusha** use `python fuck_data_brokers.py letters --match "Lusha Systems, Inc"`. Check the bilingual draft and lookup addresses on your local send page. For **AroundDeal** use `python fuck_data_brokers.py forms --match AroundDeal`. Check the form before you enter anything. If you submit it, record it with `python fuck_data_brokers.py sent REF`, replacing `REF` with the sheet's reference. The tool never submits a web form.

[Check each provider’s regional coverage and instructions](https://github.com/gary23w/f-ck_data_brokers/blob/main/docs/regional-coverage.md). Run `python fuck_data_brokers.py find` after setup. It shows the command for each service. The offline page also shows the command below each provider. Choose only a service that may hold your record.

In mainland China, `letters --match 企查查` prepares a support request. `forms --match 水滴信用` prepares a local form sheet. In Taiwan, `letters --match 鄧白氏` asks to remove your personal business contact information. In Hong Kong the same provider uses `forms --match 鄧白氏` for marketing list exclusion.

For your own number only, `letters --match HKJunkCall --my-number` in Hong Kong or `letters --match Whoscall --my-number` in Taiwan prompts for the number with +852 or +886. It appears in your draft and local request history. Never enter a verification code. Your scheduled sender can deliver drafts created separately with `letters`. Complete proof and submission yourself on the official service.

`control Vpon` opens the cookie control in Hong Kong, Macao and Taiwan. `control Bridgewell` is available in Taiwan. These links can affect the default browser. Use `find` to copy a link into another browser. `control 360` opens the mainland instructions to call from your own line.

In these four regions, `business on` records the current group of eligible work-contact sellers for future runs. New sellers need a fresh opt-in. If your old setting has no saved list, review it and opt in again. InfobelPRO and Dun & Bradstreet are available by name or with `optout-all --everyone`. The other company directories are also in `optout-all`. Leave `business` off for individual selections. Use `business off` to discard outstanding first drafts for work-contact sellers. After a change of location, old regional requests cannot be sent from a different region. Rerun `setup` and choose again. A 30-day reminder is a follow-up setting. It does not establish a statutory deadline.

## Choose a draft

[Download the offline guide and plain-text letters](https://raw.githubusercontent.com/wiki/gary23w/f-ck_data_brokers/guides/regional-opt-outs.zip). Extract the ZIP and open **Start here.html**. You can change the interface language separately from the letter. The page works locally. Following an external link opens that provider's site. The same blank drafts are available through the `fdb_optout` MCP tool.

Run this from the project folder. The installed command is `fuck-data-brokers optout`.

```
python fuck_data_brokers.py optout cn --kind listing
python fuck_data_brokers.py optout cn --kind profile
python fuck_data_brokers.py optout hk --lang en
python fuck_data_brokers.py optout mo --lang pt --kind removal
python fuck_data_brokers.py optout tw --kind followup
python fuck_data_brokers.py optout general --lang zh-Hant --kind verify
```

| Argument | Default written language | Other choices with `--lang` |
|---|---|---|
| `cn` · Mainland China | Simplified Chinese · `zh-Hans` | `en` |
| `hk` · Hong Kong | Traditional Chinese · `zh-Hant` | `en` |
| `mo` · Macao | Traditional Chinese · `zh-Hant` | `pt`, `en` |
| `tw` · Taiwan | Traditional Chinese · `zh-Hant` | `en` |
| `general` · No statute cited | English · `en` | `zh-Hans`, `zh-Hant`, `pt` |

| `--kind` | When to use it |
|---|---|
| `marketing` | Stop promotional contact without asking to delete a record. This is the default. |
| `removal` | Also ask for conditional erasure or removal of the listing while keeping service active. |
| `profile` | Remove your work contact from a professional database, including customer searches, exports and API results. |
| `listing` | Mainland only. A business listing exposes your own phone number or email. The request leaves official company registration alone. |
| `device` | Mainland only. Ask the app or its SDK provider how to withdraw from profiling through a secure channel. |
| `verify` | Ask for a less intrusive way to prove identity or control of an account. An organisation may still need verification. |
| `followup` | Ask what changed. Reply in the same thread with the original date or ticket number. |

The first line is the subject. **Replace the brackets before sending.** Use an existing account, listing link or reference where possible. Keep any other person's details out of the message. Never forward a one-time code or sign-in link. Complete any necessary identity check yourself through the organisation's official service. Do not try to authenticate as a company when you are only the person whose number appears on its page.

The standalone `optout` command prints text only. It reads no profile, creates no sendable draft, and does not change `setup`, `letters`, `auto`, replies or reminders. Keep a dated copy and a receipt. Record marketing stopped, listing hidden, source corrected, data erased and no matching record separately. A submission or a broker's assurance alone cannot establish permanent removal.

## Professional profiles across regions

For example, [AroundDeal](https://www.arounddeal.com/blog/unlocking-sales-and-marketing-success-in-the-asia-pacific-region) and [Lusha](https://www.lusha.com/data/) describe business contact coverage in all four markets. A provider's coverage table cannot tell you whether it holds your record. Use the form only if you recognise the service and want to supply the information it asks for. Use `--kind profile` for a written request through a verified channel. A letter cannot complete a verification step for you.

* [Coresignal](https://coresignal.com/privacy-rights/) shows mainland China in its [country counts for employees](https://coresignal.com/discover/retail/germany/). Select removal for your own professional profile and supply its public LinkedIn URL directly on the site.
* [AroundDeal profile removal](https://www.arounddeal.com/remove-profile) asks for your name, company, email, the AroundDeal profile URL, a public LinkedIn URL and country of residence. If you lack a link or prefer another check, use `--kind verify` with the contact in [its privacy policy, section 10](https://www.arounddeal.com/privacy-center/privacy-policy). Do not create a new public profile just to get removed.
* [Lusha’s notice](https://www.lusha.com/legal/personal-information-notice/) lists the privacy mailbox used for letters. [Lusha removal](https://www.lusha.com/privacy-center/request-removal/) uses an embedded form. [Its explanation](https://www.lusha.com/privacy-articles/why-do-i-have-to-give-lusha-more-information/) says it retains supplied identifiers to prevent future inclusion. Consider which details are already known. An email alone may leave an unlinked phone record in place.

简体中文 · 若工作联系方式被收录，可用 `--kind profile`。请先查看表格要求，勿为删除旧档案而新建公开档案。

繁體中文 · 如工作聯絡資料被收錄，可用 `--kind profile`。請先核對表格要求，避免為移除舊檔案而建立新的公開檔案。

Português · Use `--kind profile` para os contactos de trabalho. Confirme os campos exigidos. Evite criar um perfil público para retirar outro.

The services below are manual options for people who already use them or have identified a record. They are outside the broker queue.

## Mainland China

[The Personal Information Protection Law](https://www.cac.gov.cn/2021-08/20/c_1631050028355286.htm) applies to processing in mainland China. Article 3 also reaches some processing abroad, including for offering goods or services to people there or analysing their behaviour. Nationality alone does not answer that test. Articles 15 and 44 support withdrawing consent and restricting or refusing processing within the applicable limits. Article 24 addresses marketing through automated decisions. Article 27 matters when a directory reuses already-public personal information. An express objection to commercial reuse leaves the underlying lawful record as a separate issue.

Article 46 covers correction. Article 47 sets conditions for deletion, including withdrawal of consent, an exhausted purpose, expired retention and unlawful processing. Where a mandatory retention period is still running or deletion is technically difficult, the law restricts further processing to storage and necessary safeguards. Article 50 requires reasons for refusal. [Network data rules, Article 23](https://www.cac.gov.cn/2024-09/30/c_1729384452307680.htm) require a convenient request process. [Consumer rules, Article 24](https://app.www.gov.cn/govdata/gov/202403/19/513111/article.html) address commercial messages and calls to consumers. [Specific guidance for apps](https://www.miit.gov.cn/jgsj/waj/wjfb/art/2020/art_8663d2afe61b40c3beb7c65bf6ec2a64.html) discusses up to 15 working days in certain manual cases. A universal 15- or 30-day deadline would mislead users.

| What you see | Use this channel | What to expect |
|---|---|---|
| Your contact on a company profile | [企查查 · 处理联系方式](https://help.qcc.com/spt/support/handle-contact) or [客服中心](https://help.qcc.com/spt/support/home) | Select the company and phone or email. The free process may need a business credential or supporting evidence. Use support for a personal mismatch or a claimed company. Check the displayed contact afterwards. |
| Your information in 天眼查 | [Tianyancha privacy policy, rights and contact sections](https://static.tianyancha.com/webview/rights_privacy_v3.html) | Use the relevant product page or official support. Ask about the exact listing. The policy describes 15 working days following verification for reasonable requests. Public company entries may need separate review. |
| An exposed Baidu result | [百度 · 个人信息保护咨询](https://service.baidu.com/personalinformation) | At the result choose 举报反馈. For existing linked details see 设置 → 隐私设置 → 身份证号、手机号搜索展现保护. Ask the source website separately. |
| The wrong label for a mainland number | [百度号码服务](https://haoma.baidu.com/appeal) and [proof requirements](https://haoma.baidu.com/privacy/index.html) | Choose 号码申诉. Personal number appeals may require a billing or account-opening record. This corrects a label. Review what will be displayed. |
| App lists 极光 / Jiguang | [Device opt-out](https://www.jiguang.cn/disclaimer) and [policy](https://www.jiguang.cn/license/privacy) | The page asks for Android ID or IDFA. Use the provider directly only if you know the relevant identifier. Otherwise ask the app. |
| App lists 友盟+ / Umeng | [Participation opt-out](https://dip.umeng.com/opt_out.html) and [policy](https://www.umeng.com/policy.html) | The page invites device owners to contact the provider. Ask for the secure procedure through the host app if the page offers no usable control. |
| App lists TalkingData | [SDK policy](https://www.talkingdata.com/sdkprivacy.jsp?languagetype=zh_cn) and [HTTPS device page](https://www.talkingdata.com/optout.jsp?languagetype=zh_cn) | The policy also allows a request through the app developer. Use that route if the page fails or asks for an insecure connection. Do not send identifiers over HTTP. |

For suspected misuse by an app, SDK or website, [12321](https://12321.cn/user) lists complaint categories, including missing deletion controls, and asks for mobile verification. For a privacy leak on a domestic site, check [12377's narrower infringement criteria](https://www.12377.cn/jbxzxq/qqljbxzxq.html). These are complaint channels. Article 65 also provides for complaints to the department with the relevant personal information protection duties.

## Hong Kong

[PCPD direct marketing guidance, paragraphs 3.13–3.14 and 4.8–4.9](https://www.pcpd.org.hk/english/publications/files/GN_DM_e.pdf) covers sections 35G and 35L. Require the organisation to stop direct marketing, stop supplying data for that purpose and notify previous recipients in writing, free of charge. A request to remove a listing is separate. Retain proof of the objection and any later marketing for [the PCPD](https://www.pcpd.org.hk/english/news_events/media_statements/files/opt_out_e.pdf).

* [HKT customers](https://www.hkt.com/en/privacy-statement/for-customers/) can use the direct marketing section and the Group Data Protection Officer channel in section X. Identify the relevant service, leaving the line active.
* [OFCA's three registers](https://www.ofca.gov.hk/en/consumer_focus/guide/others/uemo/unsubscribe/index.html) use 1835000 from the number concerned. They cover commercial faxes, short messages and recorded calls after ten working days, with consent exceptions. Live person-to-person calls fall outside these registers. Withdraw specific consent with the sender.

## Macao

[Law 8/2005, Articles 11 and 12](https://www.al.gov.mo/file/colect/col_lei-08/po/3a.htm) · [Bilingual official text](https://images.bo.dsaj.gov.mo/bo/i/2005/34/LEI-8-2005.pdf). Object free of charge to direct marketing and other commercial prospecting. Where processing breaches the law, ask for appropriate correction, blocking or erasure and notification to recipients subject to the statutory exceptions. A limited record of the objection may be needed to prevent further marketing.

* For a .mo domain contact, [MONIC](https://monic.mo/html/notice/2019/improvement_whois_function_0612_eng.html) describes **My Contacts → Visibility**. Hiding the email replaces its public display with a contact form and leaves the registration intact.
* For unresolved misuse, [Macao’s Personal Data Protection Bureau](https://www.dspdp.gov.mo/en/complaints.html) explains how to make a complaint. Keep the original message and evidence of further contact. Review the bureau's identity requirements yourself.

## Taiwan

[Personal Data Protection Act, Articles 3, 11, 13 and 20](https://law.pdpc.gov.tw/LawContent.aspx?id=FL010627&media=print). A non-government organisation must stop marketing as soon as the person objects. For a separate Article 11 request, the decision period is 30 days, with a necessary extension of up to 30 additional days and written reasons. The deletion or cessation grounds depend on purpose, retention, legality and exceptions. Check [the provisions in force and supervisory responsibilities](https://www.pdpc.gov.tw/News_Html/100/) for the sector before escalating.

* [Chunghwa Telecom](https://123.cht.com.tw/) offers 門市查詢及預約 to locate a service centre. Ask for the customer personal data form (中華電信股份有限公司客戶個人資料申請暨處理回覆單). Specify any marketing or data you want removed while retaining service.
* [Bridgewell / 宇匯](https://www.bridgewell.com/privacy/) describes an advertising cookie control. [Vpon](https://www.vpon.com/zh-hant/privacy-policy/) describes a browser choice in section G and separate device controls. Use the affected browser or device. Clearing cookies can undo browser choices. A change to advertising preferences does not establish erasure of a profile.

*Sources checked 21 December 2026. Public instructions were reviewed without completing any identity check, submitting a form or contacting an organisation. Availability from local networks and actual outcomes remain untested.*
