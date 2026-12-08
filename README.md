# Задание 5. Обработка данных в потоке Prefect

Инструкция и скрипты автоматизированного выполнения всех пяти требований. Поток `processing_flow` в `flow.py` последовательно вызывает пять задач Prefect: проверка кластера → загрузка CSV в HDFS → Spark на YARN → регистрация Hive-таблицы → проверка чтения Beeline.

## Подготовка

Нужны Python 3.10 или 3.11 на компьютере запуска, Docker Compose v2.20+, запущенные HDFS и YARN из веток `module-1-hdfs` и `module-2-yarn` на том же Docker-хосте. Их инструкции описывают первоначальный запуск. Общая сеть — `mts-hadoop`, локальный образ — `mts-hadoop:3.4.1`. Для всех сервисов рекомендуется 16 ГБ RAM, 4 CPU и 25 ГБ диска. Первый запуск требует Интернета.

```sh
git clone --branch module-5-prefect --single-branch https://github.com/abbos-trnv/mts_module_3.git prefect-cluster
cd prefect-cluster
python -m venv .venv
```

Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

Linux:

```sh
source .venv/bin/activate
```

Установите зависимости и подготовьте инфраструктуру (HiveServer2, отдельный metastore, PostgreSQL и Spark-клиент):

```sh
python -m pip install -r requirements.txt
python lab.py up
```

`up` только готовит сервисы; обработка запускается отдельно через Prefect. Пароль PostgreSQL генерируется локально в `.env`, файл исключен из Git. Не удаляйте его при сохраненном томе БД. Подробности контейнеров и настройки HDFS приведены в `ENGINE.md` (основа из задания 4); для задания 5 используйте именно команды этого README.

## Запуск потока

Для наблюдения запустите локальный Prefect Server в отдельном терминале с активированным окружением:

```sh
prefect server start --host 127.0.0.1
```

Во втором терминале активируйте то же окружение. PowerShell:

```powershell
$env:PREFECT_API_URL='http://127.0.0.1:4200/api'
python flow.py
```

Linux:

```sh
export PREFECT_API_URL=http://127.0.0.1:4200/api
python flow.py
```

Веб-интерфейс Prefect: http://127.0.0.1:4200/. Поток выполняется на компьютере с Docker CLI; Spark-драйвер и исполнители — внутри YARN. Worker/deployment не нужны для прямого запуска flow. Планировщик по времени заданием не требуется.

## Соответствие требованиям

1. `transform_on_yarn` отправляет `job.py` через `spark-submit --master yarn --deploy-mode cluster`. В приложении создается SparkSession, проверяется master yarn и выводится application ID.
2. Конфигурация Hadoop указывает на существующие `namenode:8020` и `resourcemanager`; используется общая сеть предыдущих заданий. `check_cluster` проверяет три DataNode и три NodeManager.
3. `upload_input` предварительно загружает CSV в HDFS; затем Spark читает его по явному HDFS URI.
4. `job.py` приводит типы, очищает названия товаров, проверяет строки, вычисляет стоимость и агрегирует количество/выручку по дате и товару.
5. Spark пишет Parquet с partitionBy(dt), после его успешного завершения `register_table` выполняет CREATE EXTERNAL TABLE и MSCK REPAIR через HiveServer2. Результат доступен как таблица, а не только набор файлов. `verify_table` проверяет две партиции и четыре строки стандартным клиентом Hive.

Spark 3.5.7 и Hive 4 alpha взаимодействуют через формат Parquet и SQL-регистрацию: прямое подключение Spark к metastore не используется. Данные и таблица выделены этому заданию: `/user/root/module5`, `spark_hw5.daily_sales`.

## Проверка и повторное выполнение

В Prefect все пять задач и flow должны иметь статус Completed. В ResourceManager http://localhost:8088/ приложение `Homework-Spark-YARN` должно завершиться SUCCEEDED. Последняя задача выводит PASS после проверки четырех строк: book/2/1000.00 и pen/5/200.00 за 22 октября, book/1/500.00 и notebook/3/360.00 за 23 октября.

Повторная проверка без изменения данных: `python lab.py verify`. Повторная обработка: `python flow.py`. Данные перезаписываются, дубликаты не добавляются. Не запускайте несколько потоков одновременно: каталог и таблица фиксированы, публикация не атомарная. Читающие задачи и загрузка имеют повторы, Spark и регистрация таблицы автоматически не повторяются. При ошибке subprocess возвращает ненулевой код, задача и поток завершаются Failed, следующие шаги не выполняются. Кэш задач отключен, чтобы повторный flow действительно запускал обработку.

Остановка сервисов: `python lab.py down`, затем остановка YARN и HDFS в их папках. Prefect Server остановите Ctrl+C. Тома сохраняются.

## Статус

Артефакты подготовлены; полный запуск на реальном YARN и Prefect пока не подтвержден. Проверка синтаксиса не заменяет Completed/SUCCEEDED/PASS. Перед сдачей выполните команды выше и проверьте статусы.

[Документация Prefect о задачах](https://docs.prefect.io/v3/concepts/tasks), [Spark под YARN](https://spark.apache.org/docs/3.5.7/running-on-yarn.html).
