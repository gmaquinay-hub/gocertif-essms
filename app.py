#!/usr/bin/env python3
"""GoCertif ESSMS - Application web d'auto-évaluation HAS ESSMS"""

import os
import json
import sqlite3
import base64
from datetime import datetime
import tornado.ioloop
import tornado.web
import tornado.escape

PORT = int(os.environ.get('PORT', 5051))
DB_PATH = os.path.join(os.path.dirname(__file__), 'gocertif_essms.db')
CRITERIA_PATH = os.path.join(os.path.dirname(__file__), 'criteria_essms.json')

# Load criteria
with open(CRITERIA_PATH, 'r', encoding='utf-8') as f:
    CRITERIA = json.load(f)

CRITERIA_BY_NUM = {c['numero']: c for c in CRITERIA}

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    conn.execute('''CREATE TABLE IF NOT EXISTS evaluations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nom TEXT NOT NULL,
        etablissement TEXT,
        date_evaluation TEXT,
        evaluateur TEXT,
        type_essms TEXT DEFAULT 'EHPAD',
        notes TEXT,
        created_at TEXT DEFAULT (datetime('now'))
    )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS reponses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        evaluation_id INTEGER NOT NULL,
        critere_num TEXT NOT NULL,
        reponse TEXT DEFAULT 'NC',
        note TEXT DEFAULT '',
        plan_action TEXT DEFAULT '',
        UNIQUE(evaluation_id, critere_num),
        FOREIGN KEY(evaluation_id) REFERENCES evaluations(id)
    )''')
    conn.commit()
    conn.close()

def calculate_score(evaluation_id):
    conn = get_db()
    reponses = conn.execute(
        'SELECT critere_num, reponse FROM reponses WHERE evaluation_id = ?',
        (evaluation_id,)
    ).fetchall()
    conn.close()

    rep_map = {r['critere_num']: r['reponse'] for r in reponses}

    oui = non = na = nc = 0
    fiches_anomalie = []

    for crit in CRITERIA:
        num = crit['numero']
        rep = rep_map.get(num, 'NC')
        if rep == 'Oui':
            oui += 1
        elif rep == 'Non':
            non += 1
            if crit['niveau'] == 'Impératif':
                fiches_anomalie.append(num)
        elif rep == 'NA':
            na += 1
        else:
            nc += 1

    total_evaluable = oui + non
    score_pct = round(oui / total_evaluable * 100, 1) if total_evaluable > 0 else 0
    nb_anomalies = len(fiches_anomalie)

    if score_pct >= 80 and nb_anomalies == 0:
        niveau_decision = "Favorable"
        decision_class = "favorable"
    elif score_pct >= 60 or nb_anomalies <= 2:
        niveau_decision = "Favorable avec réserves"
        decision_class = "reserve"
    else:
        niveau_decision = "Défavorable"
        decision_class = "defavorable"

    return {
        'oui': oui, 'non': non, 'na': na, 'nc': nc,
        'total': len(CRITERIA),
        'total_evaluable': total_evaluable,
        'score_pct': score_pct,
        'fiches_anomalie': fiches_anomalie,
        'nb_anomalies': nb_anomalies,
        'niveau_decision': niveau_decision,
        'decision_class': decision_class
    }


class MainHandler(tornado.web.RequestHandler):
    def get(self):
        self.render("index.html")


class CriteriaHandler(tornado.web.RequestHandler):
    def get(self):
        self.set_header('Content-Type', 'application/json')
        self.write(json.dumps(CRITERIA, ensure_ascii=False))


class CriteriaMetaHandler(tornado.web.RequestHandler):
    def get(self):
        chapitres = {}
        thematiques = {}
        methodes = set()
        niveaux = set()
        for c in CRITERIA:
            chapitres[c['chapitre_num']] = c['chapitre']
            thematiques[c['thematique']] = True
            methodes.add(c['methode'])
            niveaux.add(c['niveau'])
        self.set_header('Content-Type', 'application/json')
        self.write(json.dumps({
            'chapitres': [{'num': k, 'titre': v} for k, v in sorted(chapitres.items())],
            'thematiques': sorted(thematiques.keys()),
            'methodes': sorted(methodes),
            'niveaux': sorted(niveaux),
            'total': len(CRITERIA)
        }, ensure_ascii=False))


class EvaluationsHandler(tornado.web.RequestHandler):
    def get(self):
        conn = get_db()
        evals = conn.execute(
            'SELECT * FROM evaluations ORDER BY created_at DESC'
        ).fetchall()
        conn.close()
        result = []
        for e in evals:
            score_data = calculate_score(e['id'])
            result.append({
                'id': e['id'],
                'nom': e['nom'],
                'etablissement': e['etablissement'],
                'date_evaluation': e['date_evaluation'],
                'evaluateur': e['evaluateur'],
                'type_essms': e['type_essms'],
                'notes': e['notes'],
                'created_at': e['created_at'],
                **score_data
            })
        self.set_header('Content-Type', 'application/json')
        self.write(json.dumps(result, ensure_ascii=False))

    def post(self):
        data = json.loads(self.request.body)
        conn = get_db()
        cur = conn.execute(
            '''INSERT INTO evaluations (nom, etablissement, date_evaluation, evaluateur, type_essms, notes)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (data.get('nom', 'Nouvelle évaluation'),
             data.get('etablissement', ''),
             data.get('date_evaluation', datetime.now().strftime('%Y-%m-%d')),
             data.get('evaluateur', ''),
             data.get('type_essms', 'EHPAD'),
             data.get('notes', ''))
        )
        eval_id = cur.lastrowid
        conn.commit()
        conn.close()
        self.set_header('Content-Type', 'application/json')
        self.write(json.dumps({'id': eval_id, 'success': True}))


class EvaluationHandler(tornado.web.RequestHandler):
    def get(self, eval_id):
        conn = get_db()
        e = conn.execute('SELECT * FROM evaluations WHERE id = ?', (eval_id,)).fetchone()
        conn.close()
        if not e:
            self.set_status(404)
            return
        score_data = calculate_score(int(eval_id))
        result = dict(e)
        result.update(score_data)
        self.set_header('Content-Type', 'application/json')
        self.write(json.dumps(result, ensure_ascii=False))

    def put(self, eval_id):
        data = json.loads(self.request.body)
        conn = get_db()
        conn.execute(
            '''UPDATE evaluations SET nom=?, etablissement=?, date_evaluation=?, evaluateur=?, type_essms=?, notes=?
               WHERE id=?''',
            (data.get('nom'), data.get('etablissement'), data.get('date_evaluation'),
             data.get('evaluateur'), data.get('type_essms'), data.get('notes'), eval_id)
        )
        conn.commit()
        conn.close()
        self.set_header('Content-Type', 'application/json')
        self.write(json.dumps({'success': True}))

    def delete(self, eval_id):
        conn = get_db()
        conn.execute('DELETE FROM reponses WHERE evaluation_id = ?', (eval_id,))
        conn.execute('DELETE FROM evaluations WHERE id = ?', (eval_id,))
        conn.commit()
        conn.close()
        self.set_header('Content-Type', 'application/json')
        self.write(json.dumps({'success': True}))


class ReponsesHandler(tornado.web.RequestHandler):
    def get(self, eval_id):
        conn = get_db()
        rows = conn.execute(
            'SELECT * FROM reponses WHERE evaluation_id = ?', (eval_id,)
        ).fetchall()
        conn.close()
        result = {r['critere_num']: {
            'reponse': r['reponse'],
            'note': r['note'],
            'plan_action': r['plan_action']
        } for r in rows}
        self.set_header('Content-Type', 'application/json')
        self.write(json.dumps(result, ensure_ascii=False))


class ReponsesBulkHandler(tornado.web.RequestHandler):
    def post(self, eval_id):
        data = json.loads(self.request.body)
        conn = get_db()
        for critere_num, rep_data in data.items():
            conn.execute(
                '''INSERT INTO reponses (evaluation_id, critere_num, reponse, note, plan_action)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(evaluation_id, critere_num) DO UPDATE SET
                   reponse=excluded.reponse, note=excluded.note, plan_action=excluded.plan_action''',
                (eval_id, critere_num,
                 rep_data.get('reponse', 'NC'),
                 rep_data.get('note', ''),
                 rep_data.get('plan_action', ''))
            )
        conn.commit()
        conn.close()
        score = calculate_score(int(eval_id))
        self.set_header('Content-Type', 'application/json')
        self.write(json.dumps({'success': True, 'score': score}))


class ScoreHandler(tornado.web.RequestHandler):
    def get(self, eval_id):
        score = calculate_score(int(eval_id))
        self.set_header('Content-Type', 'application/json')
        self.write(json.dumps(score))


class ExportExcelHandler(tornado.web.RequestHandler):
    def get(self, eval_id):
        from openpyxl import Workbook
        from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
        from openpyxl.utils import get_column_letter
        import io

        conn = get_db()
        e = conn.execute('SELECT * FROM evaluations WHERE id = ?', (eval_id,)).fetchone()
        reponses = conn.execute('SELECT * FROM reponses WHERE evaluation_id = ?', (eval_id,)).fetchall()
        conn.close()

        if not e:
            self.set_status(404)
            return

        rep_map = {r['critere_num']: dict(r) for r in reponses}
        score = calculate_score(int(eval_id))

        wb = Workbook()
        ws_score = wb.active
        ws_score.title = "Résumé"

        # Colors
        GREEN = PatternFill("solid", fgColor="27AE60")
        RED = PatternFill("solid", fgColor="E74C3C")
        ORANGE = PatternFill("solid", fgColor="F39C12")
        BLUE = PatternFill("solid", fgColor="2980B9")
        LIGHT_BLUE = PatternFill("solid", fgColor="D6EAF8")
        LIGHT_GREEN = PatternFill("solid", fgColor="D5F5E3")
        LIGHT_RED = PatternFill("solid", fgColor="FADBD8")
        LIGHT_ORANGE = PatternFill("solid", fgColor="FDEBD0")
        LIGHT_GREY = PatternFill("solid", fgColor="F2F3F4")
        WHITE = Font(color="FFFFFF", bold=True)
        DARK = Font(color="2C3E50", bold=True)

        # Header
        ws_score['A1'] = "GoCertif ESSMS - Rapport d'évaluation HAS"
        ws_score['A1'].font = Font(bold=True, size=14, color="2C3E50")
        ws_score.merge_cells('A1:F1')

        headers_info = [
            ('Établissement', e['etablissement'] or ''),
            ('Type ESSMS', e['type_essms'] or 'EHPAD'),
            ('Évaluateur', e['evaluateur'] or ''),
            ('Date évaluation', e['date_evaluation'] or ''),
            ('Nom évaluation', e['nom']),
        ]
        for i, (label, val) in enumerate(headers_info, 3):
            ws_score[f'A{i}'] = label
            ws_score[f'A{i}'].font = Font(bold=True)
            ws_score[f'B{i}'] = val

        # Score summary
        ws_score['A9'] = "RÉSULTATS"
        ws_score['A9'].font = Font(bold=True, size=12, color="2C3E50")
        ws_score.merge_cells('A9:F9')

        score_rows = [
            ('Score global', f"{score['score_pct']}%"),
            ('Critères Oui', score['oui']),
            ('Critères Non', score['non']),
            ('Critères NA', score['na']),
            ('Non cotés', score['nc']),
            ('Fiches anomalie', score['nb_anomalies']),
            ('Niveau de décision', score['niveau_decision']),
        ]
        for i, (label, val) in enumerate(score_rows, 10):
            ws_score[f'A{i}'] = label
            ws_score[f'A{i}'].font = Font(bold=True)
            ws_score[f'B{i}'] = val

        # Criteria sheet
        ws = wb.create_sheet("Grille d'évaluation")
        headers = ['N°', 'Chapitre', 'Thématique', 'Objectif', 'Critère', 'Niveau', 'Méthode', 'Réponse', 'Note', "Plan d'action"]
        for col, h in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=h)
            cell.fill = BLUE
            cell.font = WHITE
            cell.alignment = Alignment(horizontal='center', wrap_text=True)

        for row_idx, crit in enumerate(CRITERIA, 2):
            num = crit['numero']
            rep_data = rep_map.get(num, {})
            rep = rep_data.get('reponse', 'NC')

            if rep == 'Oui':
                fill = LIGHT_GREEN
            elif rep == 'Non':
                fill = LIGHT_RED
            elif rep == 'NA':
                fill = LIGHT_ORANGE
            else:
                fill = LIGHT_GREY

            values = [num, crit['chapitre'], crit['thematique'], crit['objectif'],
                      crit['titre'], crit['niveau'], crit['methode'], rep,
                      rep_data.get('note', ''), rep_data.get('plan_action', '')]
            for col, val in enumerate(values, 1):
                cell = ws.cell(row=row_idx, column=col, value=val)
                cell.fill = fill
                cell.alignment = Alignment(wrap_text=True, vertical='top')
                if col == 6 and val == 'Impératif':
                    cell.font = Font(bold=True, color="C0392B")

        # Column widths
        widths = [8, 20, 30, 40, 60, 12, 20, 10, 25, 30]
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w

        buffer = io.BytesIO()
        wb.save(buffer)
        buffer.seek(0)

        nom_fichier = f"GoCertif_ESSMS_{e['nom'].replace(' ', '_')}.xlsx"
        self.set_header('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        self.set_header('Content-Disposition', f'attachment; filename="{nom_fichier}"')
        self.write(buffer.getvalue())


class ExportPDFHandler(tornado.web.RequestHandler):
    def get(self, eval_id):
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
        from reportlab.lib.units import mm
        import io

        conn = get_db()
        e = conn.execute('SELECT * FROM evaluations WHERE id = ?', (eval_id,)).fetchone()
        reponses = conn.execute('SELECT * FROM reponses WHERE evaluation_id = ?', (eval_id,)).fetchall()
        conn.close()

        if not e:
            self.set_status(404)
            return

        rep_map = {r['critere_num']: dict(r) for r in reponses}
        score = calculate_score(int(eval_id))

        buffer = io.BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=landscape(A4),
                                leftMargin=10*mm, rightMargin=10*mm,
                                topMargin=10*mm, bottomMargin=10*mm)

        styles = getSampleStyleSheet()
        title_style = ParagraphStyle('title', parent=styles['Heading1'], fontSize=14, textColor=colors.HexColor('#2C3E50'))
        normal_small = ParagraphStyle('small', parent=styles['Normal'], fontSize=7, leading=9)

        elements = []
        elements.append(Paragraph("GoCertif ESSMS – Rapport d'évaluation HAS", title_style))
        elements.append(Spacer(1, 5*mm))

        # Info table
        info_data = [
            ['Établissement:', e['etablissement'] or '-', 'Type ESSMS:', e['type_essms'] or 'EHPAD'],
            ['Évaluateur:', e['evaluateur'] or '-', 'Date:', e['date_evaluation'] or '-'],
            ['Évaluation:', e['nom'], 'Score:', f"{score['score_pct']}%"],
            ['Décision:', score['niveau_decision'], 'Anomalies:', str(score['nb_anomalies'])],
        ]
        info_table = Table(info_data, colWidths=[35*mm, 70*mm, 35*mm, 70*mm])
        info_table.setStyle(TableStyle([
            ('FONTSIZE', (0,0), (-1,-1), 8),
            ('FONTNAME', (0,0), (0,-1), 'Helvetica-Bold'),
            ('FONTNAME', (2,0), (2,-1), 'Helvetica-Bold'),
            ('GRID', (0,0), (-1,-1), 0.5, colors.grey),
            ('BACKGROUND', (0,0), (0,-1), colors.HexColor('#EBF5FB')),
            ('BACKGROUND', (2,0), (2,-1), colors.HexColor('#EBF5FB')),
        ]))
        elements.append(info_table)
        elements.append(Spacer(1, 5*mm))

        # Criteria table
        headers = ['N°', 'Thématique', 'Critère', 'Niveau', 'Rép.', 'Note']
        data = [headers]
        col_widths = [15*mm, 45*mm, 120*mm, 20*mm, 15*mm, 50*mm]

        COLOR_MAP = {
            'Oui': colors.HexColor('#D5F5E3'),
            'Non': colors.HexColor('#FADBD8'),
            'NA': colors.HexColor('#FDEBD0'),
            'NC': colors.HexColor('#F2F3F4'),
        }

        row_styles = []
        for row_i, crit in enumerate(CRITERIA, 1):
            num = crit['numero']
            rep_data = rep_map.get(num, {})
            rep = rep_data.get('reponse', 'NC')
            note = rep_data.get('note', '')

            row = [
                Paragraph(num, normal_small),
                Paragraph(crit['thematique'], normal_small),
                Paragraph(crit['titre'], normal_small),
                Paragraph(crit['niveau'], normal_small),
                Paragraph(rep, normal_small),
                Paragraph(note, normal_small),
            ]
            data.append(row)
            bg = COLOR_MAP.get(rep, colors.white)
            row_styles.append(('BACKGROUND', (0, row_i), (-1, row_i), bg))

        table = Table(data, colWidths=col_widths, repeatRows=1)
        table_style = TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#2980B9')),
            ('TEXTCOLOR', (0,0), (-1,0), colors.white),
            ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
            ('FONTSIZE', (0,0), (-1,0), 8),
            ('GRID', (0,0), (-1,-1), 0.3, colors.grey),
            ('FONTSIZE', (0,1), (-1,-1), 7),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ])
        for style_args in row_styles:
            table_style.add(*style_args)
        table.setStyle(table_style)
        elements.append(table)

        doc.build(elements)
        buffer.seek(0)

        nom_fichier = f"GoCertif_ESSMS_{e['nom'].replace(' ', '_')}.pdf"
        self.set_header('Content-Type', 'application/pdf')
        self.set_header('Content-Disposition', f'attachment; filename="{nom_fichier}"')
        self.write(buffer.getvalue())


def make_app():
    return tornado.web.Application([
        (r'/', MainHandler),
        (r'/api/criteria', CriteriaHandler),
        (r'/api/criteria/meta', CriteriaMetaHandler),
        (r'/api/evaluations', EvaluationsHandler),
        (r'/api/evaluations/(\d+)', EvaluationHandler),
        (r'/api/evaluations/(\d+)/reponses', ReponsesHandler),
        (r'/api/evaluations/(\d+)/reponses/bulk', ReponsesBulkHandler),
        (r'/api/evaluations/(\d+)/score', ScoreHandler),
        (r'/api/evaluations/(\d+)/export/excel', ExportExcelHandler),
        (r'/api/evaluations/(\d+)/export/pdf', ExportPDFHandler),
    ], template_path=os.path.join(os.path.dirname(__file__), 'templates'),
       debug=False)


if __name__ == '__main__':
    init_db()
    app = make_app()
    app.listen(PORT)
    print(f"GoCertif ESSMS démarré sur http://localhost:{PORT}")
    tornado.ioloop.IOLoop.current().start()
