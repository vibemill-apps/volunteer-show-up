import os
import sqlite3
from flask import Flask, render_template, request, redirect, url_for, session, flash
from datetime import datetime
from functools import wraps

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'dev-secret-change-me')

DATABASE = 'volunteer.db'

BLOCKED_WORDS = ['spam', 'badword', 'toxic']

def get_db():
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    return db

def init_db():
    with app.app_context():
        db = get_db()
        db.executescript('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS shifts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                nonprofit TEXT NOT NULL,
                description TEXT NOT NULL,
                date TEXT NOT NULL,
                time TEXT NOT NULL,
                poster_id INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (poster_id) REFERENCES users(id)
            );
            CREATE TABLE IF NOT EXISTS signups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shift_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                status TEXT DEFAULT 'pending',
                checked_in INTEGER DEFAULT 0,
                hours_worked REAL DEFAULT 0,
                impact_notes TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (shift_id) REFERENCES shifts(id),
                FOREIGN KEY (user_id) REFERENCES users(id)
            );
            CREATE TABLE IF NOT EXISTS reactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shift_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                reaction_type TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (shift_id) REFERENCES shifts(id),
                FOREIGN KEY (user_id) REFERENCES users(id),
                UNIQUE(shift_id, user_id, reaction_type)
            );
            CREATE TABLE IF NOT EXISTS comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shift_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                parent_id INTEGER,
                content TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (shift_id) REFERENCES shifts(id),
                FOREIGN KEY (user_id) REFERENCES users(id),
                FOREIGN KEY (parent_id) REFERENCES comments(id)
            );
        ''')
        db.commit()

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in first.')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def check_blocked(text):
    text_lower = text.lower()
    for word in BLOCKED_WORDS:
        if word in text_lower:
            return True
    return False

@app.route('/')
def index():
    db = get_db()
    shifts = db.execute('''
        SELECT s.*, u.username AS poster_name,
        (SELECT COUNT(*) FROM signups WHERE shift_id = s.id) AS signup_count,
        (SELECT COUNT(*) FROM reactions WHERE shift_id = s.id) AS reaction_count,
        (SELECT COUNT(*) FROM comments WHERE shift_id = s.id) AS comment_count
        FROM shifts s
        JOIN users u ON s.poster_id = u.id
        ORDER BY s.created_at DESC
    ''').fetchall()
    
    # Leaderboard: total hours checked-in
    leaderboard = db.execute('''
        SELECT u.username, SUM(si.hours_worked) AS total_hours, COUNT(si.id) AS shifts_done
        FROM signups si
        JOIN users u ON si.user_id = u.id
        WHERE si.checked_in = 1
        GROUP BY u.id
        ORDER BY total_hours DESC
        LIMIT 10
    ''').fetchall()
    
    db.close()
    return render_template('feed.html', shifts=shifts, leaderboard=leaderboard)

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        if not username or not password:
            flash('Username and password required.')
            return redirect(url_for('register'))
        if check_blocked(username):
            flash('Username contains blocked words.')
            return redirect(url_for('register'))
        db = get_db()
        try:
            db.execute('INSERT INTO users (username, password) VALUES (?, ?)', (username, password))
            db.commit()
            flash('Registration successful. Please log in.')
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash('Username already taken.')
        finally:
            db.close()
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        db = get_db()
        user = db.execute('SELECT * FROM users WHERE username = ? AND password = ?', (username, password)).fetchone()
        db.close()
        if user:
            session['user_id'] = user['id']
            session['username'] = user['username']
            flash('Logged in successfully.')
            return redirect(url_for('index'))
        flash('Invalid credentials.')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out.')
    return redirect(url_for('index'))

@app.route('/post_shift', methods=['GET', 'POST'])
@login_required
def post_shift():
    if request.method == 'POST':
        title = request.form['title']
        nonprofit = request.form['nonprofit']
        description = request.form['description']
        date = request.form['date']
        time = request.form['time']
        if not title or not nonprofit or not description or not date or not time:
            flash('All fields required.')
            return redirect(url_for('post_shift'))
        if check_blocked(title + description):
            flash('Post contains blocked words.')
            return redirect(url_for('post_shift'))
        db = get_db()
        db.execute('INSERT INTO shifts (title, nonprofit, description, date, time, poster_id) VALUES (?, ?, ?, ?, ?, ?)',
                   (title, nonprofit, description, date, time, session['user_id']))
        db.commit()
        db.close()
        flash('Shift posted!')
        return redirect(url_for('index'))
    return render_template('post_shift.html')

@app.route('/shift/<int:shift_id>')
def shift_detail(shift_id):
    db = get_db()
    shift = db.execute('''
        SELECT s.*, u.username AS poster_name
        FROM shifts s
        JOIN users u ON s.poster_id = u.id
        WHERE s.id = ?
    ''', (shift_id,)).fetchone()
    
    if not shift:
        flash('Shift not found.')
        return redirect(url_for('index'))
    
    comments = db.execute('''
        SELECT c.*, u.username AS author_name
        FROM comments c
        JOIN users u ON c.user_id = u.id
        WHERE c.shift_id = ? AND c.parent_id IS NULL
        ORDER BY c.created_at ASC
    ''', (shift_id,)).fetchall()
    
    # Get replies for each comment
    comments_list = []
    for comment in comments:
        replies = db.execute('''
            SELECT c.*, u.username AS author_name
            FROM comments c
            JOIN users u ON c.user_id = u.id
            WHERE c.parent_id = ?
            ORDER BY c.created_at ASC
        ''', (comment['id'],)).fetchall()
        comments_list.append({'comment': comment, 'replies': replies})
    
    # Signup info
    signed_up = False
    if 'user_id' in session:
        signup = db.execute('SELECT * FROM signups WHERE shift_id = ? AND user_id = ?', (shift_id, session['user_id'])).fetchone()
        signed_up = signup is not None
    
    # Reactions for this shift
    reactions = db.execute('SELECT reaction_type, COUNT(*) as cnt FROM reactions WHERE shift_id = ? GROUP BY reaction_type', (shift_id,)).fetchall()
    
    db.close()
    return render_template('shift_detail.html', shift=shift, comments=comments_list, signed_up=signed_up, reactions=reactions)

@app.route('/signup/<int:shift_id>')
@login_required
def signup_shift(shift_id):
    db = get_db()
    existing = db.execute('SELECT * FROM signups WHERE shift_id = ? AND user_id = ?', (shift_id, session['user_id'])).fetchone()
    if existing:
        flash('Already signed up for this shift.')
    else:
        db.execute('INSERT INTO signups (shift_id, user_id) VALUES (?, ?)', (shift_id, session['user_id']))
        db.commit()
        flash('Signed up for shift!')
    db.close()
    return redirect(url_for('shift_detail', shift_id=shift_id))

@app.route('/checkin/<int:shift_id>')
@login_required
def checkin(shift_id):
    db = get_db()
    signup = db.execute('SELECT * FROM signups WHERE shift_id = ? AND user_id = ?', (shift_id, session['user_id'])).fetchone()
    if signup and not signup['checked_in']:
        # In real app, you'd verify via QR code. We'll just set hours.
        # For demo, set 2 hours default
        db.execute('UPDATE signups SET checked_in = 1, hours_worked = 2.0 WHERE id = ?', (signup['id'],))
        db.commit()
        flash('Checked in! 2 hours recorded.')
    else:
        flash('Not signed up or already checked in.')
    db.close()
    return redirect(url_for('shift_detail', shift_id=shift_id))

@app.route('/react/<int:shift_id>/<reaction_type>')
@login_required
def react(shift_id, reaction_type):
    valid_reactions = ['like', 'heart', 'applause']
    if reaction_type not in valid_reactions:
        flash('Invalid reaction.')
        return redirect(url_for('shift_detail', shift_id=shift_id))
    db = get_db()
    try:
        db.execute('INSERT OR IGNORE INTO reactions (shift_id, user_id, reaction_type) VALUES (?, ?, ?)',
                   (shift_id, session['user_id'], reaction_type))
        db.commit()
    except:
        pass
    db.close()
    return redirect(url_for('shift_detail', shift_id=shift_id))

@app.route('/comment/<int:shift_id>', methods=['POST'])
@login_required
def add_comment(shift_id):
    content = request.form['content']
    parent_id = request.form.get('parent_id')
    if not content:
        flash('Comment cannot be empty.')
        return redirect(url_for('shift_detail', shift_id=shift_id))
    if check_blocked(content):
        flash('Comment contains blocked words.')
        return redirect(url_for('shift_detail', shift_id=shift_id))
    db = get_db()
    db.execute('INSERT INTO comments (shift_id, user_id, parent_id, content) VALUES (?, ?, ?, ?)',
               (shift_id, session['user_id'], parent_id, content))
    db.commit()
    db.close()
    flash('Comment added!')
    return redirect(url_for('shift_detail', shift_id=shift_id))

@app.route('/my_shifts')
@login_required
def my_shifts():
    db = get_db()
    signups = db.execute('''
        SELECT s.title, s.nonprofit, s.date, s.time, si.checked_in, si.hours_worked, si.impact_notes, si.status
        FROM signups si
        JOIN shifts s ON si.shift_id = s.id
        WHERE si.user_id = ?
        ORDER BY s.date DESC
    ''', (session['user_id'],)).fetchall()
    db.close()
    return render_template('my_shifts.html', signups=signups)

if __name__ == '__main__':
    init_db()
    app.run(debug=True)
# not sure why
