import argparse
from Utils import ProjManager


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("-ch", "--character", type=str, help="Character name")
    parser.add_argument("-env", "--environment", type=str, help="Environment name")
    parser.add_argument("-pr", "--prop", type=str, help="Prop name")
    parser.add_argument("-r", "--rnd", type=str, help="Rnd name")
    parser.add_argument("-j", "--job", type=str, help="Job name")
    parser.add_argument("-seq", "--sequence", type=str, help="Sequence name")
    parser.add_argument("-sh", "--shot", type=str, help="Shot name")
    args = parser.parse_args()

    project = ProjManager("/mnt/Projects")
    if args.job:
        project.create_job(args.job, "job_template.json")

    if args.sequence and not args.shot:
        project.create_component(args.sequence)

    elif args.sequence and args.shot:
        project.create_component(args.sequence, args.shot, "component_template.json")

    if args.character or args.environment or args.prop or args.rnd:
        project.create_asset(vars(args), "component_template.json")

    else:
        parser.print_help()


if __name__ == "__main__":
    main()
