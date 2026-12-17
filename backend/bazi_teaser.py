"""Exact 3-pillar (Year, Month, Day) solar Can-Chi teaser for the free lead magnet.

Uses standard Julian Day Number for the Day Pillar (100% exact) and Meeus solar
longitude for solar terms (Tiet Khi) to determine Year & Month Pillars accurately
for the Vietnam UTC+7 timezone. Grounded strictly in the 3 Manh Phai books for
Day Master (Nhat Chu) nature notes.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

CAN = ["Giáp", "Ất", "Bính", "Đinh", "Mậu", "Kỷ", "Canh", "Tân", "Nhâm", "Quý"]
CHI = ["Tý", "Sửu", "Dần", "Mão", "Thìn", "Tỵ", "Ngọ", "Mùi", "Thân", "Dậu", "Tuất", "Hợi"]
CAN_ELEMENT = ["Mộc", "Mộc", "Hỏa", "Hỏa", "Thổ", "Thổ", "Kim", "Kim", "Thủy", "Thủy"]
CAN_POLARITY = ["Dương", "Âm", "Dương", "Âm", "Dương", "Âm", "Dương", "Âm", "Dương", "Âm"]
CHI_ELEMENT = ["Thủy", "Thổ", "Mộc", "Mộc", "Thổ", "Hỏa", "Hỏa", "Thổ", "Kim", "Kim", "Thổ", "Thủy"]

# Day Master (Nhat Chu) concise plain-Vietnamese reflections grounded in Trung_cap.md Ch. III
DAY_MASTER_NOTES = {
    "Giáp": {
        "image": "Cây lớn",
        "headline": "Bạn thuộc kiểu gánh vác được việc lớn, nhưng khó chịu khi bị trói tay.",
        "body": "Tính thẳng, trọng nguyên tắc, càng ở môi trường rõ ràng bạn càng phát huy. Khi đã quyết một chuyện thì ít quay đầu, nhưng cũng dễ mệt vì ôm quá nhiều trách nhiệm về mình.",
        "locked": [
            "Vì sao cùng là người giỏi mà có năm bạn bật mạnh, có năm làm mãi không ra tiền?",
            "Kiểu người yêu nào thực sự hợp để đi đường dài với tính thẳng của bạn?",
            "2027 - 2031: năm nào thuận để mở rộng, năm nào nên giữ vốn?",
        ],
    },
    "Ất": {
        "image": "Dây leo, hoa cỏ",
        "headline": "Bên ngoài mềm mỏng, bên trong bạn lì và thích nghi nhanh hơn người khác nghĩ.",
        "body": "Bạn không thích đối đầu trực diện nhưng rất biết cách xoay xở để giữ phần mình. Càng ở môi trường nhiều biến động, khả năng kết nối và uyển chuyển càng giúp bạn đi xa.",
        "locked": [
            "Bạn nên tự làm chủ hay nương vào một tổ chức lớn để kiếm tiền bền hơn?",
            "Trong tình cảm, vì sao bạn hay hy sinh nhiều nhưng lại dễ thấy hụt hẫng?",
            "Bước ngoặt quan trọng nhất của bạn trong 5 năm tới rơi vào năm nào?",
        ],
    },
    "Bính": {
        "image": "Mặt trời",
        "headline": "Bạn sống rõ ràng, nhiệt và khó giấu cảm xúc - làm gì cũng muốn thấy kết quả thật.",
        "body": "Bạn dễ tạo ấn tượng và được chú ý, không hợp kiểu âm thầm mãi một chỗ. Tuy nhiên lúc nóng lên lại hay quyết nhanh quá mức, dễ mất điểm hoặc tốn tiền vào việc không cần thiết.",
        "locked": [
            "Nghề nghiệp nào giúp bạn vừa có tiếng nói vừa giữ được tiền thực sự?",
            "Điểm nghẽn nào khiến chuyện tiền bạc của bạn lúc lên rất nhanh, lúc hụt sâu?",
            "2027 - 2031: đâu là năm thuận nhất để đổi việc hoặc tiến xa trong tình duyên?",
        ],
    },
    "Đinh": {
        "image": "Ánh đèn",
        "headline": "Bạn nhìn người và nhìn việc rất sâu, thường cảm thấy trước khi chuyện xảy ra.",
        "body": "Bên ngoài điềm tĩnh nhưng đầu óc ít khi ngừng suy nghĩ. Bạn hợp làm việc cần chiều sâu, tư duy hoặc tinh tế; chỉ cần tránh để tâm lý dao động quá lâu trước một quyết định lớn.",
        "locked": [
            "Bạn đang giữ một thế mạnh ẩn nào chưa được khai thác để ra tiền?",
            "Chuyện tình yêu của bạn nên cưới sớm hay muộn mới yên?",
            "Năm nào trong 5 năm tới dễ mở ra cơ hội lớn nhất cho bạn?",
        ],
    },
    "Mậu": {
        "image": "Đất lớn",
        "headline": "Bạn chậm mà chắc, đã tin ai thì rất bền nhưng khó đổi ý giữa chừng.",
        "body": "Bạn tạo cảm giác đáng tin cậy cho người xung quanh, không thích phô trương hay chạy theo mốt ngắn hạn. Điểm dễ kẹt là đôi khi giữ cái cũ quá lâu nên lỡ mất nhịp chuyển mình.",
        "locked": [
            "Tiền của bạn nên tích lũy theo hướng an toàn hay có giai đoạn phải bứt phá?",
            "Vì sao bạn thường khó mở lòng nhưng lại hay nặng lòng với người cũ?",
            "2027 - 2031: đâu là thời điểm đẹp nhất để chốt tài sản hoặc đổi hướng?",
        ],
    },
    "Kỷ": {
        "image": "Đất vườn",
        "headline": "Bạn khéo tính toán, để ý chi tiết nhỏ mà người khác dễ bỏ qua.",
        "body": "Bạn linh hoạt và chu đáo, biết cách sắp xếp mọi thứ gọn gàng theo ý mình. Nhưng vì suy nghĩ nhiều phương án cùng lúc, đôi khi bạn mất năng lượng vào việc lo xa thay vì bắt tay làm ngay.",
        "locked": [
            "Nên tập trung 1 nguồn thu chính hay làm song song nhiều việc mới hợp?",
            "Mẫu người bạn đời nào giúp bạn thấy yên tâm thực sự thay vì phải lo toan?",
            "5 năm tới có năm nào cần đặc biệt cẩn thận chuyện tiền bạc và sức khỏe?",
        ],
    },
    "Canh": {
        "image": "Sắt thép",
        "headline": "Bạn dứt khoát, trọng lý và thích giải quyết dứt điểm hơn là vòng vo.",
        "body": "Khi vào việc bạn làm rất nhanh, có bản lĩnh trước áp lực. Nhưng đôi khi thẳng tay và cầu rõ ràng quá mức lại vô tình làm căng các mối quan hệ gần gũi nhất.",
        "locked": [
            "Năng lực thực chiến của bạn hợp nhất với lĩnh vực nào để tăng thu nhập nhanh?",
            "Vì sao chuyện tình cảm của bạn dễ có giai đoạn thử thách mạnh trước khi ổn định?",
            "2027 - 2031: năm nào là cơ hội bứt tốc, năm nào cần kìm bớt cái tôi?",
        ],
    },
    "Tân": {
        "image": "Trang sức, vàng ngọc",
        "headline": "Bạn tinh tế, có gu và khá khắt khe với cả bản thân lẫn người đối diện.",
        "body": "Bạn chú trọng chất lượng và sự tử tế, khó làm đại khái cho xong. Chính sự tự trọng cao và tiêu chuẩn rõ ràng khiến bạn nổi bật, nhưng cũng làm bạn kén môi trường và kén người đi cùng.",
        "locked": [
            "Cơ chế kiếm tiền nào hợp với nét sắc sảo và gu thẩm mỹ của bạn nhất?",
            "Bạn thực sự hợp người hơn tuổi, bằng tuổi hay nhỏ tuổi hơn?",
            "Trong 5 năm tới, thời điểm nào công việc của bạn dễ được ghi nhận nhất?",
        ],
    },
    "Nhâm": {
        "image": "Sông biển",
        "headline": "Bạn linh hoạt, thông minh nhanh nhạy và không thích bị đóng khung một chỗ.",
        "body": "Bạn nhìn tổng thể giỏi, xoay chuyển tình huống tốt và ưa tự do. Điểm cần để ý là khi không có mục tiêu đủ lớn, bạn rất dễ chán nhanh hoặc phân tán sức sang nhiều hướng cùng lúc.",
        "locked": [
            "Làm sao biến sự linh hoạt của bạn thành tiền đều đặn thay vì lúc có lúc hết?",
            "Tình duyên của bạn là người mang lại bình yên hay nhiều cảm xúc thất thường?",
            "2027 - 2031: năm nào dễ có bước đi xa (đổi chỗ ở, đổi việc, mở rộng)?",
        ],
    },
    "Quý": {
        "image": "Mưa móc",
        "headline": "Bạn kín kẽ, giỏi quan sát và thường nắm phần hiểu trước khi lên tiếng.",
        "body": "Bề ngoài hiền hòa nhưng bên trong bạn tính xa và có chủ kiến riêng. Bạn hợp môi trường cần trí óc, chiến lược hoặc tư vấn; chỉ cần tránh giữ quá nhiều chuyện trong lòng một mình.",
        "locked": [
            "Nguồn tài lớn của bạn đến từ chuyên môn sâu, hợp tác hay tự xoay vốn?",
            "Điều gì đang lặp lại âm thầm trong chuyện tình cảm của bạn?",
            "Năm nào trong 5 năm tới thuận để giải quyết dứt điểm điều bạn đang trăn trở?",
        ],
    },
}


CHI_MAIN_STEM = [
    "Quý", "Kỷ", "Giáp", "Ất", "Mậu", "Bính", "Đinh", "Kỷ", "Canh", "Tân", "Mậu", "Nhâm",
]

# Classic Manh Phai Day Pillar notes grounded in So_cap.md / Trung_cap.md (can-chi-tuong-rules.md)
SPECIAL_DAY_PILLARS = {
    "Đinh Sửu": (
        "Nội Thực thần · Kim Tài khố",
        "Trụ Đinh Sửu mang tượng riêng trong Manh Phái: bề ngoài trầm tĩnh nhưng bên trong có chiều sâu với nghiên cứu khó, tư duy hệ thống hoặc huyền học.",
    ),
    "Tân Sửu": (
        "Trong đục thấy trong",
        "Sách gốc gọi Tân Sửu là cách gạn lọc trong hoàn cảnh rối: môi trường càng thử thách bạn càng dễ giữ chuẩn mực và đứng vững lâu hơn người khác.",
    ),
    "Giáp Dần": (
        "Tọa Lộc · Mộc sống",
        "Cây lớn đứng vững trên rễ thật. Sách ghi người ngày Giáp Dần thường có trí nhớ và sức bền tinh thần nổi bật, chỉ kỵ bị va chạm mạnh vào trụ ngày.",
    ),
    "Bính Tuất": (
        "Mang tượng · Hỏa khố",
        "Nguồn sáng nằm sẵn trên kho kín. Bạn thường giấu thực lực chứ không khoe sớm; điều cần soi kỹ là năm và vận nào mở được kho này ra.",
    ),
    "Đinh Mùi": (
        "Mang tượng · Đất nóng",
        "Ánh đèn đi cùng đất khô nóng: nội lực bền và tự trọng cao, nhưng dễ tự gồng quá lâu trong chuyện gia đình hoặc sức khỏe nếu thiếu tiết chế.",
    ),
    "Bính Thìn": (
        "Mang tượng · Thủy khố",
        "Mặt trời soi qua vùng ẩm thấp: vẻ ngoài rõ ràng nhưng nội tâm nhiều tầng nghĩ; thành bại phụ thuộc mạnh vào việc trụ Giờ có giữ được độ sáng hay không.",
    ),
    "Mậu Thìn": (
        "Mang tượng · Thủy khố",
        "Đất dày ôm kho nước lớn, thường có duyên với tài sản bền, quy hoạch hoặc công việc tầm nhìn dài. Điểm mấu chốt là kho này đang đóng hay đang mở.",
    ),
    "Mậu Thân": (
        "Mang tượng · Thực sinh Tài",
        "Đất lớn sinh Kim chắc: hợp làm việc cần logic, số liệu, kỹ thuật hoặc tài chính thực chiến; hiếm khi thích kiểu nói suông không ra kết quả.",
    ),
    "Kỷ Dậu": (
        "Mang tượng · Đất nuôi ngọc",
        "Khéo sắp xếp chi tiết và có gu thẩm mỹ rõ. Bạn hay nhìn ra điểm chưa ổn trước người khác, nhưng dễ mệt nếu cái gì cũng muốn tự tay chỉnh cho hoàn hảo.",
    ),
    "Canh Tý": (
        "Mang tượng · Kim sinh Thủy",
        "Sắt thép gặp dòng chảy linh hoạt: đầu óc sắc bén, quyết nhanh và trọng sự sòng phẳng; điều dễ làm bạn phân tâm là cảm xúc ẩn phía sau vẻ cứng rắn.",
    ),
    "Tân Hợi": (
        "Mang tượng · Ngọc gặp nước tĩnh",
        "Sách ví tổ hợp Tân + Hợi gần với bút mực, viết lách hoặc chuyên môn tinh tế: bạn hợp làm sâu bằng chất xám riêng hơn là chạy theo ồn ào.",
    ),
    "Nhâm Dần": (
        "Mang tượng · Nước sinh Mộc",
        "Dòng nước lớn nuôi cây vươn thẳng: thông minh nhanh nhạy, càng bước ra ngoài và xoay chuyển nhiều bạn càng dễ gặp cơ hội lớn.",
    ),
    "Quý Mão": (
        "Mang tượng · Mưa nuôi hoa",
        "Tinh tế, khéo cảm nhận và dễ tạo thiện cảm với người đối diện. Trụ Giờ sẽ quyết định bạn hợp đi đường an toàn hay nên bứt khỏi vùng quen thuộc.",
    ),
    "Ất Tỵ": (
        "Mang tượng · Hoa cỏ gặp sáng",
        "Lanh lợi, thích ứng nhanh và biết cách làm nổi bật năng lực đúng lúc. Điểm đáng soi là nguồn sáng bên dưới đang giúp bạn bật lên hay làm hao sức.",
    ),
    "Giáp Ngọ": (
        "Mang tượng · Gỗ gặp lửa",
        "Thẳng tính, nhiệt huyết và dễ được chú ý khi vào việc; nhưng vì năng lượng đốt nhanh nên dễ kiệt sức nếu ôm đồm quá nhiều vai cùng lúc.",
    ),
}

# Exact Yang-stem Yangren (Duong Nhan) branches in Manh Phai (Trung_cap Ch. IV)
DUONG_NHAN_MAP = {"Giáp": "Mão", "Bính": "Ngọ", "Mậu": "Mùi", "Canh": "Dậu", "Nhâm": "Tý"}

# Exact Ten-God fallback hints grounded in thap-than-y-tu.md
TEN_GOD_HINTS = {
    "Tỷ Kiên": (
        "Tọa Lộc tại ngày",
        "Bạn tự trụ vững bằng chính nội lực của mình, độc lập và khó dựa dẫm người khác. Sách Manh Phái lưu ý: trụ ngày tọa Lộc rất kỵ va chạm mạnh vì chạm thẳng nền tảng thân thể và gia đạo.",
    ),
    "Kiếp Tài": (
        "Tọa Tỷ Kiếp",
        "Bạn có sức chịu áp lực cao và tinh thần cạnh tranh rõ. Khi hợp tác hoặc chuyện tình cảm căng lên, ranh giới giữa bản lĩnh và bốc đồng lại rất sát nhau.",
    ),
    "Thực Thần": (
        "Tọa Thực Thần",
        "Bên trong bạn có sự điềm đạm, trọng trải nghiệm thật và khá tinh về chuyên môn hoặc khẩu tài. Điểm mấu chốt cần soi ở trụ Giờ là sức sáng tạo này có ra thành tiền bền hay không.",
    ),
    "Thương Quan": (
        "Tọa Thương Quan",
        "Thông minh nhanh nhạy, không thích bị đóng khung; nhưng sách Manh Phái nói rõ phía sau sự sắc sảo ấy bạn lại khá nhạy cảm và dễ bất an với hiện trạng.",
    ),
    "Chính Tài": (
        "Tọa Chính Tài",
        "Bạn thực tế, giữ chữ tín và coi trọng giá trị cầm nắm được hơn là lời hứa đẹp. Cần thêm trụ Giờ để biết bạn hợp giữ nhịp ổn định hay sẽ có năm bật mạnh.",
    ),
    "Thiên Tài": (
        "Tọa Thiên Tài",
        "Nhạy với cơ hội và thích sự xoay chuyển rộng rãi hơn là gò bó một nguồn thu cố định. Đường tiền bền hay bấp bênh phụ thuộc trực tiếp vào cách 4 trụ tương tác.",
    ),
    "Chính Quan": (
        "Tọa Chính Quan",
        "Có nguyên tắc, trọng trách nhiệm và dễ được giao vai trò cầm trịch. Đôi khi vì giữ khuôn phép quá kỹ mà bạn tự đặt lên vai nhiều áp lực không cần thiết.",
    ),
    "Thất Sát": (
        "Tọa Thất Sát",
        "Chịu lực tốt, ý chí mạnh và ít khi chịu đứng yên dưới bóng người khác. Sách gốc phân rất rõ: nếu Sát có đường hóa giải thì thành bản lĩnh lớn, thiếu hóa giải dễ tự mệt vì đa nghi hoặc căng thẳng.",
    ),
    "Chính Ấn": (
        "Tọa Chính Ấn",
        "Bạn coi trọng sự tử tế, nền tảng kiến thức và cảm giác an tâm lâu dài. Điểm dễ vướng là khi ở vùng an toàn quá lâu, bạn có thể chậm ra quyết định trước cơ hội mới.",
    ),
    "Thiên Ấn": (
        "Tọa Thiên Ấn",
        "Trực giác sắc và hay nhìn ra lối đi riêng mà số đông ít để ý; bạn hợp chiều sâu chuyên môn, tư vấn hoặc lĩnh vực đặc thù hơn là làm việc đại trà.",
    ),
}


def _ten_god(dm_idx: int, target_idx: int) -> str:
    dm_el = dm_idx // 2
    tg_el = target_idx // 2
    same_pol = (dm_idx % 2) == (target_idx % 2)
    diff = (tg_el - dm_el) % 5
    if diff == 0:
        return "Tỷ Kiên" if same_pol else "Kiếp Tài"
    if diff == 1:
        return "Thực Thần" if same_pol else "Thương Quan"
    if diff == 2:
        return "Thiên Tài" if same_pol else "Chính Tài"
    if diff == 3:
        return "Thất Sát" if same_pol else "Chính Quan"
    return "Thiên Ấn" if same_pol else "Chính Ấn"


def _day_pillar_hint(day_can_idx: int, day_chi_idx: int) -> dict:
    dm_name = CAN[day_can_idx]
    chi_name = CHI[day_chi_idx]
    pillar_name = f"{dm_name} {chi_name}"
    if pillar_name in SPECIAL_DAY_PILLARS:
        tag, text = SPECIAL_DAY_PILLARS[pillar_name]
    elif DUONG_NHAN_MAP.get(dm_name) == chi_name:
        tag = "Tọa Dương Nhận"
        text = (
            f"Ngày {pillar_name} mang khí Dương Nhận ở trụ ngày: quyết liệt, dám xông pha việc khó "
            "nhưng khi đối đầu căng thẳng rất dễ mất hòa khí hoặc hao sức."
        )
    else:
        main_stem = CHI_MAIN_STEM[day_chi_idx]
        tg = _ten_god(day_can_idx, CAN.index(main_stem))
        tag, text = TEN_GOD_HINTS[tg]
    return {
        "pillar": pillar_name,
        "tag": tag,
        "text": text,
        "hook": f"Cùng là trụ {pillar_name}, nhưng chỉ cần khác giờ sinh là khác hẳn đường tiền bạc, tình duyên và năm đổi vận.",
    }


def _julian_day_utc(year: int, month: int, day: int, hour: float = 0.0) -> float:
    y, m = year, month
    if m <= 2:
        y -= 1
        m += 12
    a = y // 100
    b = 2 - a + a // 4
    return int(365.25 * (y + 4716)) + int(30.6001 * (m + 1)) + day + hour / 24.0 + b - 1524.5


def _solar_longitude_deg(jd: float) -> float:
    """Apparent ecliptic longitude of the Sun (Meeus low-accuracy, ~0.01 deg)."""
    t = (jd - 2451545.0) / 36525.0
    l0 = (280.46646 + t * (36000.76983 + 0.0003032 * t)) % 360.0
    m = (357.52911 + t * (35999.05029 - 0.0001537 * t)) % 360.0
    m_rad = math.radians(m)
    c = (
        (1.914602 - t * (0.004817 + 0.000014 * t)) * math.sin(m_rad)
        + (0.019993 - 0.000101 * t) * math.sin(2.0 * m_rad)
        + 0.000289 * math.sin(3.0 * m_rad)
    )
    true_long = l0 + c
    omega = math.radians(125.04 - 1934.136 * t)
    apparent = true_long - 0.00569 - 0.00478 * math.sin(omega)
    return apparent % 360.0


def compute_solar_three_pillars(year: int, month: int, day: int) -> dict:
    """Compute Year, Month, and Day Can-Chi pillars for a solar date (sampled at 12:00 VN = 05:00 UTC)."""
    # Validate calendar date
    datetime(year, month, day)

    # Day Pillar: anchor 2000-01-01 = JDN 2451545 = Mậu Ngọ (can=4, chi=6)
    jdn = int(math.floor(_julian_day_utc(year, month, day, 12.0) + 0.5))
    delta = jdn - 2451545
    day_can = (4 + delta) % 10
    day_chi = (6 + delta) % 12

    # Solar longitude at noon Vietnam time (UTC+7 -> 05:00 UTC)
    jd_utc = _julian_day_utc(year, month, day, 5.0)
    lon = _solar_longitude_deg(jd_utc)

    # Month branch by 30-degree solar terms starting at Lập Xuân (315 deg -> Dần, branch index 2)
    # 315..345: Dần(2), 345..15: Mão(3), 15..45: Thìn(4), ..., 285..315: Sửu(1)
    month_offset = int(((lon - 315.0) % 360.0) // 30.0)  # 0..11
    month_chi = (2 + month_offset) % 12

    # BaZi year changes at Lập Xuân (315 deg)
    bazi_year = year
    if month == 1 or (month == 2 and lon < 315.0 and lon >= 270.0):
        bazi_year = year - 1

    year_can = (bazi_year - 4) % 10
    year_chi = (bazi_year - 4) % 12

    # Month stem by Ngũ Hổ Độn: Dần month stem = ((year_can % 5) * 2 + 2) % 10
    month_can = ((year_can % 5) * 2 + 2 + month_offset) % 10

    dm_name = CAN[day_can]
    note = DAY_MASTER_NOTES[dm_name]

    return {
        "birth_date_display": f"{day:02d}/{month:02d}/{year}",
        "pillars": [
            {
                "label": "Năm",
                "can": CAN[year_can],
                "chi": CHI[year_chi],
                "can_element": CAN_ELEMENT[year_can],
                "chi_element": CHI_ELEMENT[year_chi],
            },
            {
                "label": "Tháng",
                "can": CAN[month_can],
                "chi": CHI[month_chi],
                "can_element": CAN_ELEMENT[month_can],
                "chi_element": CHI_ELEMENT[month_chi],
            },
            {
                "label": "Ngày (Bạn)",
                "can": dm_name,
                "chi": CHI[day_chi],
                "can_element": CAN_ELEMENT[day_can],
                "chi_element": CHI_ELEMENT[day_chi],
                "is_day_master": True,
            },
        ],
        "day_master": {
            "can": dm_name,
            "chi": CHI[day_chi],
            "polarity": CAN_POLARITY[day_can],
            "element": CAN_ELEMENT[day_can],
            "image": note["image"],
            "headline": note["headline"],
            "body": note["body"],
            "locked": note["locked"],
        },
        "pillar_hint": _day_pillar_hint(day_can, day_chi),
        "disclaimer": "Đây mới là tầng ngày sinh (chưa gồm giờ sinh). Để đọc chính xác tiền bạc, tình yêu và 5 năm tới cần đủ giờ sinh.",
    }
